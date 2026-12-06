import sys, subprocess, os, asyncio
from playwright.async_api import async_playwright
KEYS=sys.argv[1].split(","); MODE=sys.argv[2] if len(sys.argv)>2 else "full"
async def one(b,k):
    p=await b.new_page(viewport={"width":1280,"height":720})
    import json as _j; _d=_j.load(open("/home/claude/ofc/durs.json")).get(k); await p.goto(f"file:///home/claude/ofc/concepts.html?k={k}" + ("&d=" + ",".join(map(str,_d)) if _d else "")); await p.wait_for_timeout(300)
    errs=[]; p.on("pageerror",lambda e:errs.append(str(e)))
    T=await p.evaluate("TOTAL")
    if MODE=="peek":
        for t in [2,4+13*0+9,4+13*1+9,4+13*2+9,4+13*3+9,T-2]:
            if t>T: continue
            await p.evaluate(f"render({t})"); await p.screenshot(path=f"/tmp/peek_{k}_{int(t)}.jpg",type="jpeg",quality=85)
        print(k,T,errs); return
    tmp=f"/home/claude/ofc/out/{k}.silent.tmp.mp4"
    ff=subprocess.Popen(["ffmpeg","-y","-loglevel","error","-f","image2pipe","-framerate","30","-c:v","mjpeg","-i","-","-c:v","libx264","-preset","veryfast","-crf","20","-pix_fmt","yuv420p","-movflags","+faststart",tmp],stdin=subprocess.PIPE)
    n=int(T*30)
    for i in range(n):
        await p.evaluate(f"render({i/30})")
        ff.stdin.write(await p.screenshot(type="jpeg",quality=92))
    ff.stdin.close(); rc=ff.wait()
    if rc==0: os.rename(tmp,f"/home/claude/ofc/out/{k}.silent.mp4")
    print(k,T,rc,errs,flush=True); await p.close()
async def main():
    os.makedirs("/home/claude/ofc/out",exist_ok=True)
    async with async_playwright() as pw:
        b=await pw.chromium.launch()
        await asyncio.gather(*[one(b,k) for k in KEYS])
asyncio.run(main())
