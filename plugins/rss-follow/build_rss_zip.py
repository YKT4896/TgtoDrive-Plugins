from pathlib import Path
import os, json, tempfile, zipfile, subprocess, sys, re
d=Path('src')
p=json.loads((d/'plugin.json').read_text(encoding='utf8'))
assert re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',p['version'])
files=['plugin.json','plugin.py','staging.py','reconcile.py','series.py','follow.py','mikan.py','control.py','drive_guard.py','chase.py','animehub.py','README.md','page.html','page.css','page.js']
def fields(children):
    for c in children:
        if c['type']=='field':yield c['name']
        yield from fields(c.get('children',[]))
assert sorted(fields(p['ui']['components']))==sorted(i['name'] for i in p['inputs'])
name=f"rss-follow-v{p['version']}.zip"
out=Path('dist')
out.mkdir(exist_ok=True)
name=out/name
with zipfile.ZipFile(name,'w',zipfile.ZIP_DEFLATED) as z:
    for f in files:z.write(d/f,f)
with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(name) as z:
    assert not z.testzip() and z.namelist()==files
    z.extractall(tmp)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_zip.py',tmp],check=True)
    env=os.environ.copy()
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v012.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v013.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v016.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v019.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v020.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v021.py',tmp],check=True,env=env)
    subprocess.run([sys.executable,'-B','-X','utf8','test_rss_v0200.py',tmp],check=True,env=env)
    for mode in ('UPDATE','RECOVERY','STOCK','PROGRESS','LAYOUT'):
        subprocess.run(['node','test_rss_page.cjs',tmp],check=True,env={**env,'RSS_'+mode+'_UI':'1'})
    subprocess.run(['node','test_rss_page.cjs',tmp],check=True)
print(name,Path(name).stat().st_size)
