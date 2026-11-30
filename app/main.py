import asyncio, base64, ipaddress, socket
from urllib.parse import urlsplit, urljoin
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from playwright.async_api import async_playwright
from pathlib import Path

app = FastAPI(title='TestPilot AI')
class Scan(BaseModel):
    url: str
    authorized: bool = False

async def public_url(url):
    try:
        p=urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password: return False
        infos=await asyncio.get_running_loop().getaddrinfo(p.hostname,p.port or (443 if p.scheme=='https' else 80),type=socket.SOCK_STREAM)
        return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except Exception: return False

@app.get('/',response_class=HTMLResponse)
async def home(): return Path(__file__).with_name('index.html').read_text()

@app.post('/api/scan')
async def scan(req: Scan):
    if not req.authorized: raise HTTPException(400,'Confirm authorization first.')
    url=req.url.strip()
    if not await public_url(url): raise HTTPException(400,'Enter a public HTTP(S) URL; private addresses are blocked in this starter.')
    findings=[]; results=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        try:
            for name,w,h in [('Desktop',1440,900),('Tablet',768,1024),('Mobile',390,844)]:
                ctx=await browser.new_context(viewport={'width':w,'height':h},service_workers='block',accept_downloads=False)
                async def route_handler(route):
                    r=route.request
                    if r.method not in ('GET','HEAD') or not await public_url(r.url): await route.abort()
                    else: await route.continue_()
                await ctx.route('**/*',route_handler)
                page=await ctx.new_page(); errors=[]; failed=[]
                page.on('pageerror',lambda e: errors.append(str(e)[:350]))
                page.on('response',lambda r: failed.append({'url':r.url,'status':r.status}) if r.status>=400 else None)
                try:
                    response=await page.goto(url,wait_until='domcontentloaded',timeout=20000)
                    await page.wait_for_timeout(800)
                    data=await page.evaluate('''() => ({title:document.title, width:document.documentElement.scrollWidth, links:[...document.querySelectorAll('a[href]')].map(a=>a.href).filter(x=>/^https?:/.test(x)), buttons:document.querySelectorAll('button,[role=button]').length, forms:document.forms.length, brokenImages:[...document.images].filter(i=>i.complete&&!i.naturalWidth).map(i=>i.src).slice(0,20)})''')
                    status=response.status if response else None
                    if status and status>=400: findings.append({'device':name,'severity':'High','message':f'Page returned HTTP {status}'})
                    if data['width']>w+4: findings.append({'device':name,'severity':'Medium','message':f'Horizontal overflow: {data["width"]} px on {w} px viewport (review needed)'})
                    for e in errors[:10]: findings.append({'device':name,'severity':'Medium','message':'JavaScript exception: '+e})
                    for e in failed[:10]: findings.append({'device':name,'severity':'Medium','message':f'HTTP {e["status"]}: {e["url"]}'})
                    for i in data['brokenImages']: findings.append({'device':name,'severity':'Low','message':'Image failed to load: '+i})
                    shot=base64.b64encode(await page.screenshot(type='jpeg',quality=65,timeout=10000)).decode()
                    results.append({'device':name,'width':w,'height':h,'status':status,'title':data['title'],'links':len(set(data['links'])),'buttons':data['buttons'],'forms':data['forms'],'screenshot':shot})
                except Exception as e: findings.append({'device':name,'severity':'High','message':'Navigation or capture failed: '+str(e)[:350]})
                finally: await ctx.close()
        finally: await browser.close()
    return {'url':url,'devices':results,'findings':findings}
