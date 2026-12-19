"""Public, text-rich landing pages and crawler discovery for Fast Videos Downloader."""
from flask import Blueprint, Response
from html import escape

seo_pages = Blueprint('fvd_seo_pages', __name__)
BASE = 'https://fastvideosdownloader.com'
PAGES = {
 '/video-compressor/': {
  'title':'Online Video Compressor | Fast Videos Downloader',
  'description':'Compress your own MP4 and other supported video files online. Choose a smaller file size or higher quality and download the processed video.',
  'headline':'Compress video files online',
  'intro':'Large videos can be difficult to send or upload. Our video compressor uses FFmpeg-based encoding to help reduce file size while giving you control over the quality tradeoff.',
  'steps':['Open Media Tools and select the video compressor option.','Upload a video you own or have permission to edit.','Choose the available compression settings, process the video, then download the result.'],
  'faq':[('Does compression always preserve video quality?', 'No. Smaller video files usually involve some loss of image detail. Choose quality settings based on your needs.'), ('Can I use it on my phone?', 'Yes. The Media Tools workspace is browser-based and can be accessed from an iPhone or other supported device.')]
 },
 '/video-converter/': {
  'title':'Online Video Converter | MP4, WebM & More',
  'description':'Convert your own videos to MP4, WebM, MKV or supported audio formats with an online media converter.',
  'headline':'Convert video and audio formats',
  'intro':'Different devices and platforms accept different media formats. Convert files you own between supported formats using the online workspace.',
  'steps':['Open the Media Tools workspace.','Upload your video or audio and choose a supported output format.','Start the conversion, review the result and download your file.'],
  'faq':[('What video formats are available?', 'Supported options include MP4, WebM and MKV. Actual compatibility depends on the input and the available encoders.'), ('Can I extract audio?', 'Where supported, you can convert video into an audio format such as MP3 or WAV.')]
 },
 '/video-editor/': {
  'title':'Online Video Editor | Trim, Rotate & Adjust Videos',
  'description':'Use Fast Videos Downloader media tools to trim, rotate and adjust your own video files in an online workspace.',
  'headline':'Edit your videos in your browser',
  'intro':'Make common video edits without a full desktop editing suite. The workspace offers processing tasks such as trimming, rotating and adjusting playback speed.',
  'steps':['Open the Media Tools workspace and select a video-editing task.','Upload a clip and choose the editing parameters.','Process the edit, preview the output if available, and download it.'],
  'faq':[('Does editing run on my phone?', 'The interface opens in a mobile browser, while processing happens on the server.'), ('Are uploads stored permanently?', 'Files are intended to be temporary. Availability and deletion depend on the configured retention and cleanup process.')]
 }
}

# FVD_CONTENT_MOBILE_2026_V2: useful original content for each landing page
MORE_CONTENT = {
 '/video-compressor/': [
  ('Choose the right compression level', 'Video compression balances file size, processing time and picture quality. High-motion clips and fine textures may need a higher bitrate to look good. A short test export is a good way to compare results before processing a longer video.'),
  ('Why file sizes change', 'The final file size depends on the original codec, frame rate, resolution, video duration and compression settings. Compressing an already heavily compressed file might save very little space, and changing formats can sometimes make a file larger.'),
  ('Mobile upload tips', 'For large clips, use a stable connection and leave the browser open until the upload finishes. Uploaded files are processed on the server, so processing speed will depend on the current queue and video length.'),
 ],
 '/video-converter/': [
  ('Which format should you choose?', 'MP4 is a practical choice for many phones and common video players. WebM may suit web workflows, while MKV is a flexible container for advanced playback. Compatibility depends on the codecs inside each container, not only the file extension.'),
  ('Audio-only conversion', 'If you only need sound from a clip, a supported audio conversion can create MP3 or WAV files. MP3 is often smaller; WAV files are frequently larger and useful for subsequent editing.'),
  ('What conversion can and cannot do', 'Changing formats does not recover detail already lost during earlier compression. The output may also have a different size or take longer to process depending on the selected codec.'),
 ],
 '/video-editor/': [
  ('Trim a clip', 'Trimming can keep the part of a video you want to share. Select the start and end points carefully, then confirm that the exported video begins and ends where you expect.'),
  ('Rotate or adjust playback speed', 'Rotation helps correct landscape and portrait orientation. Speed changes can make clips shorter or longer; sound may also be affected depending on the processing option.'),
  ('Protect your original recording', 'Work from a copy whenever possible and review the processed file before deleting your original. Some editing operations re-encode the video and may introduce quality changes.'),
 ],
}

STYLE = """body{margin:0;background:#0e1524;color:#e6ebf5;font:16px/1.7 system-ui,-apple-system,Arial,sans-serif}
main{max-width:860px;margin:auto;padding:26px 20px 60px}nav{display:flex;gap:18px;flex-wrap:wrap;font-size:14px}
a{color:#ffc56c}h1{font-size:clamp(30px,5vw,46px);line-height:1.2}h2{font-size:23px;margin-top:30px}
.card{background:#161f33;border:1px solid #2a3853;border-radius:14px;padding:20px;margin:20px 0}
.cta{display:inline-block;background:#f6a73b;color:#241605;text-decoration:none;font-weight:700;border-radius:10px;padding:12px 18px;margin:14px 0}
li{margin:10px 0}footer{margin-top:45px;color:#a2afc8;border-top:1px solid #2a3853;padding-top:15px}
:focus-visible{outline:3px solid #f6a73b;outline-offset:3px}"""

@seo_pages.after_request
def cache_public_pages(response):
    from flask import request
    if request.path in PAGES and response.status_code == 200:
        response.headers['Cache-Control'] = 'public, max-age=300'
    return response

@seo_pages.get('/robots.txt')
def robots():
    return Response('User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /tools/api/\nDisallow: /healthz\nSitemap: '+BASE+'/sitemap.xml\n'.replace('\n','\n'), mimetype='text/plain')

@seo_pages.get('/sitemap.xml')
def sitemap():
    paths=['/', '/tools/'] + list(PAGES)
    xml='<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    xml+=''.join('<url><loc>'+BASE+path+'</loc></url>' for path in paths)
    xml+='</urlset>'
    return Response(xml, mimetype='application/xml')

@seo_pages.get('/video-compressor/')
@seo_pages.get('/video-converter/')
@seo_pages.get('/video-editor/')
def landing_page():
    from flask import request
    path=request.path
    data=PAGES[path]
    steps=''.join('<li>'+escape(x)+'</li>' for x in data['steps'])
    faq=''.join('<div class="card"><h3>'+escape(q)+'</h3><p>'+escape(a)+'</p></div>' for q,a in data['faq'])
    head='<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    head+='<title>'+escape(data['title'])+'</title><meta name="description" content="'+escape(data['description'],quote=True)+'">'
    head+='<link rel="canonical" href="'+BASE+path+'"><meta name="robots" content="index,follow">'
    head+='<meta property="og:title" content="'+escape(data['title'],quote=True)+'">'
    head+='<meta property="og:description" content="'+escape(data['description'],quote=True)+'">'
    head+='<meta property="og:url" content="'+BASE+path+'">'
    body='<nav><a href="/">Home</a><a href="/tools/">Media Tools</a><a href="/video-compressor/">Compressor</a><a href="/video-converter/">Converter</a><a href="/video-editor/">Editor</a></nav>'
    body+='<h1>'+escape(data['headline'])+'</h1><p>'+escape(data['intro'])+'</p>'
    body+='<a class="cta" href="/tools/">Open Media Tools</a>'
    body+='<h2>How to use this tool</h2><ol>'+steps+'</ol><h2>Frequently asked questions</h2>'+faq
    body+='<h2>Helpful tips</h2>'+''.join('<section class="card"><h3>'+escape(h)+'</h3><p>'+escape(p)+'</p></section>' for h,p in MORE_CONTENT[path])
    body+='<footer>Fast Videos Downloader · Process only files you own or have permission to use.</footer>'
    return '<!doctype html><html lang="en"><head>'+head+'<style>'+STYLE+'</style></head><body><main>'+body+'</main></body></html>'
