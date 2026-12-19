#!/usr/bin/env python3
"""Local browser checks against smoke-test data. Requires optional playwright.
Runs only against a disposable Redis instance (database 12).
"""
import json
import os
import secrets
import shutil
import tempfile
import threading
from pathlib import Path
if os.getenv('ALLOW_DISPOSABLE_REDIS') != '1':
    raise SystemExit('Requires ALLOW_DISPOSABLE_REDIS=1 and a disposable Redis instance.')
os.environ.pop('STUDIO_REDIS_URL', None)
from werkzeug.security import generate_password_hash
password=secrets.token_urlsafe(24)
fixture = Path(tempfile.mkdtemp(prefix='fv-browser-fixture-'))
shutil.copytree(json.loads(Path('docs/smoke-result.json').read_text())['folder'], fixture, dirs_exist_ok=True)
os.environ.update(STUDIO_ENABLED='1', STUDIO_SECRET_KEY=secrets.token_hex(32),
                  STUDIO_PASSWORD_HASH=generate_password_hash(password), STUDIO_COOKIE_SECURE='0',
                  STUDIO_DATA_DIR=str(fixture), STUDIO_REDIS_DB='12')
from studio import store
from studio.config import project_dir
p=store.history()[0]
for path in project_dir(p['id']).glob('*.json'):
    details=json.loads(path.read_text())
    if 'width' not in details or not path.with_suffix('.mp4').exists():
        continue
    kind='preview' if details['width']==720 else 'export'
    p['clips'][0][kind]=dict(file=path.with_suffix('.mp4').name,**details)
p['bundle']=True
store.save(p)
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import app
server=make_server('127.0.0.1',0,app,threaded=True)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
base=f'http://127.0.0.1:{server.server_port}'
try:
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True, executable_path=os.getenv('STUDIO_BROWSER_EXECUTABLE') or shutil.which('chromium'), args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':1440,'height':1000})
        errors=[]
        page.on('pageerror',lambda error: errors.append(str(error)))
        page.goto(base+'/')
        assert page.get_by_role('link', name='Podcast Studio ↗').is_visible()
        assert page.get_by_role('link', name='Open Media Tools').first.is_visible()
        page.locator('#theme-toggle').click()
        page.locator('#lang-toggle').click()
        assert page.locator('html').get_attribute('lang') == 'ur'
        page.locator('#lang-toggle').click()
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth')
        page.goto(base+'/video-compressor/')
        assert page.get_by_role('link', name='Media Tools', exact=True).first.is_visible()
        page.goto(base+'/tools/')
        assert page.locator('input[type=file]').is_visible()
        page.set_viewport_size({'width':1440,'height':1000})
        page.goto(base+'/studio/')
        page.locator('#password').fill(password)
        page.get_by_role('button',name='Enter studio').click()
        page.wait_for_url('**/studio/')
        page.get_by_role('heading',name='Start with your podcast').wait_for()
        page.screenshot(path=str(fixture / 'desktop.png'),full_page=True)
        page.locator('#history button').first.click()
        page.locator('#clip-form').wait_for(state='visible')
        page.wait_for_function('() => document.getElementById("preview").readyState >= 1')
        assert page.locator('#download-clip').is_visible()
        page.screenshot(path=str(fixture / 'editor.png'),full_page=True)
        page.set_viewport_size({'width':390,'height':844})
        page.screenshot(path=str(fixture / 'mobile.png'),full_page=True)
        assert page.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile overflow'
        page.wait_for_function('() => document.getElementById("source-player").readyState >= 1')
        page.evaluate('() => { document.getElementById("source-player").currentTime = 2; }')
        page.locator('#set-start').click()
        assert page.locator('#start').input_value() == '00:00:02.000'
        page.locator('#end').fill('00:00:22.000')
        page.locator('#trim-start').focus()
        page.locator('#trim-start').press('ArrowRight')
        assert page.locator('#start').input_value() == '00:00:02.001'
        page.locator('#aspect').select_option('4:5')
        page.locator('#quality').select_option('original')
        page.locator('#title').fill('Reviewed title')
        page.get_by_role('button',name='Save changes',exact=True).click()
        page.wait_for_function('() => document.getElementById("message").textContent.includes("Changes saved")')
        page.get_by_role('button',name='Export selected clips',exact=True).click()
        page.wait_for_function('() => document.getElementById("message").textContent.includes("Render and review")')
        page.get_by_text("Import reviewed SRT captions", exact=True).click()
        page.get_by_label("Paste SRT captions").fill(
            "1\n00:00:02,100 --> 00:00:03,250\nHost: First voice\nGuest: Second voice"
        )
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Import captions").click()
        page.get_by_text("Reviewed captions imported. Render new previews.").wait_for()
        page.locator('#logout').click()
        page.wait_for_url('**/studio/login')
        assert page.request.get(base+'/studio/api/projects').status==401
        assert not errors,errors
        phone = browser.new_page(**pw.devices["iPhone 13"])
        file_url = base + "/api/jobs/iphonefixture/file"
        downloads = []
        phone.on("download", lambda download: downloads.append(download))
        phone.route("**/api/jobs", lambda route: route.fulfill(json={"jobs": [{
            "id": "iphonefixture", "status": "done", "filename": "iphone.mp4",
            "url": "https://example.test/fixture", "progress": 100,
        }]}))
        phone.route(file_url, lambda route: route.fulfill(
            body=b"download fixture", headers={
                "Content-Type": "video/mp4",
                "Content-Disposition": 'attachment; filename="iphone.mp4"',
            },
        ))
        phone.goto(base + "/")
        save = phone.get_by_role("link", name="Save to iPhone")
        save.wait_for()
        assert not downloads
        assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        with phone.expect_download() as downloaded:
            save.click()
        assert downloaded.value.suggested_filename == "iphone.mp4"
        assert len(downloads) == 1
        phone.close()
        browser.close()
    print('PASS: login, dashboard, project, playable preview, edit invalidation, export guard, mobile overflow, iPhone manual save and logout; no page errors.')
finally:
    server.shutdown()
    shutil.rmtree(fixture, ignore_errors=True)
