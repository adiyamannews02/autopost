"""Adıyaman News: RSS -> önizleme. Bu sürüm hiçbir platforma gönderi yapmaz."""
import argparse
import hashlib
import io
import json
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from defusedxml import ElementTree as ET
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('autopost')
SESSION = requests.Session()
SESSION.headers['User-Agent'] = 'AdiyamanNews-AutoPost/1.0 (RSS preview)'
Image.MAX_IMAGE_PIXELS = 40_000_000


def fetch(url, limit=15_000_000):
    # Never accept local/file URLs or unbounded response bodies.
    if urlsplit(url).scheme not in ('http', 'https'):
        raise ValueError('HTTP(S) adresi gerekli')
    with SESSION.get(url, timeout=(10, 30), stream=True) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError('Yanıt boyut sınırı aşıldı')
        return bytes(data)


def local(tag):
    return tag.rsplit('}', 1)[-1].lower()


def plain(s):
    return ' '.join(BeautifulSoup(s or '', 'html.parser').get_text(' ', strip=True).split())


def read_feed(raw, base):
    root = ET.fromstring(raw)
    out, seen = [], set()
    for item in root.iter():
        if local(item.tag) not in ('item', 'entry'):
            continue
        def get(*names):
            for child in item:
                if local(child.tag) in names:
                    value = ''.join(child.itertext()).strip()
                    if value:
                        return value
            return ''
        title = plain(get('title'))
        link = next((c.get('href') or (c.text or '').strip() for c in item
                     if local(c.tag) == 'link' and c.get('rel', 'alternate') == 'alternate'), '')
        link = urljoin(base, link) if link else ''
        if not title or not link or urlsplit(link).scheme not in ('http', 'https'):
            continue
        if link in seen:
            continue
        seen.add(link)
        images = []
        for c in item.iter():
            name = local(c.tag)
            url = c.get('url') or c.get('href')
            mime = c.get('type', '')
            if name in ('thumbnail', 'enclosure', 'content', 'image') and url:
                if name == 'thumbnail' or mime.startswith('image/') or c.get('medium') == 'image' or re.search(r'\.(jpg|jpeg|png|webp)(?:[?#]|$)', url, re.I):
                    images.append(urljoin(link, url))
            if name == 'image' and c.text and c.text.strip().startswith(('http', '/')):
                images.append(urljoin(link, c.text.strip()))
        description = get('description', 'summary', 'encoded', 'content')
        for img in BeautifulSoup(description, 'html.parser').select('img[src]'):
            images.append(urljoin(link, img['src']))
        out.append({'id': hashlib.sha256(link.encode()).hexdigest()[:16], 'title': title,
                    'url': link, 'description': plain(description),
                    'published': get('pubdate', 'published', 'updated', 'date'),
                    'images': list(dict.fromkeys(images))})
    if not out:
        raise ValueError('RSS/Atom içinde geçerli haber bulunamadı.')
    return out


def photo_for(item):
    candidates = list(item['images'])
    # Prefer the news page's own cover, if available; RSS remains the fallback.
    try:
        soup = BeautifulSoup(fetch(item['url'], 5_000_000), 'html.parser')
        for selector in ('meta[property="og:image"]', 'meta[name="twitter:image"]', 'meta[property="og:image:secure_url"]'):
            for meta in soup.select(selector):
                if meta.get('content'):
                    candidates.insert(0, urljoin(item['url'], meta['content']))
    except Exception as exc:
        LOG.warning('Haber sayfası alınamadı: %s', exc)
    for url in dict.fromkeys(candidates):
        try:
            with Image.open(io.BytesIO(fetch(url))) as raw:
                img = ImageOps.exif_transpose(raw).convert('RGB')
            if min(img.size) < 150:
                continue
            return img, url
        except Exception as exc:
            LOG.warning('Fotoğraf okunamadı: %s', exc)
    raise ValueError('Haberin uygun orijinal fotoğrafı bulunamadı')


def upper_tr(text):
    return text.translate(str.maketrans({'i': 'İ', 'ı': 'I'})).upper()


def font(size):
    for path in ('/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf',
                 '/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
                 'C:/Windows/Fonts/arialbd.ttf', 'DejaVuSans-Bold.ttf'):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    raise RuntimeError('Türkçe destekli kalın font bulunamadı')


def wrap(text, f, width):
    lines, line = [], ''
    for word in text.split():
        if f.getlength(word) > width:
            return None
        trial = f'{line} {word}'.strip()
        if f.getlength(trial) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def render(photo, title, height, dest, highlight=True):
    w = 1080
    split = int(height * .53)
    im = Image.new('RGB', (w, height))
    im.paste(ImageOps.fit(photo, (w, split), method=Image.Resampling.LANCZOS, centering=(.5, .42)), (0, 0))
    draw = ImageDraw.Draw(im)
    for y in range(split, height):
        t = (y-split)/max(1,height-split)
        draw.line((0,y,w,y), fill=(int(104-53*t), int(7-4*t), int(11-5*t)))
    draw.polygon([(810,split),(900,split),(1080,split+270),(1080,height),(1015,height),(1050,split+300)], fill=(118,8,13))
    draw.polygon([(925,split),(980,split),(1080,split+140),(1080,split+255)], fill=(165,13,20))
    for i in range(8,0,-1):
        draw.line((0,split+i,w,split+i), fill=(max(100,255-i*16),max(9,100-i*10),max(12,100-i*10)))
    draw.line((0,split,w,split), fill=(255,199,199), width=3)
    draw.polygon([(0,split-23),(338,split-23),(295,split+52),(0,split+52)], fill='white')
    with Image.open(ROOT/'assets/logo.png') as logo:
        logo = ImageOps.contain(logo.convert('RGB'), (270,58), Image.Resampling.LANCZOS)
        im.paste(logo, (22,split-14))
    left, top, width, bottom = 48, split+76, 984, height-66
    headline = upper_tr(' '.join(title.split()))
    for size in range(120,25,-2):
        f = font(size)
        lines = wrap(headline, f, width)
        if not lines:
            continue
        boxes = [f.getbbox(line) for line in lines]
        gap = max(8, round(size*.13))
        needed = sum(b[3]-b[1] for b in boxes) + gap*(len(lines)-1)
        if needed <= bottom-top:
            break
    else:
        raise ValueError('Başlık taşmadan yerleştirilemedi; manuel düzenleme gerekli')
    y = top+(bottom-top-needed)//2
    for index,(line,bbox) in enumerate(zip(lines,boxes)):
        color = (255,68,69) if highlight and len(lines)>1 and index==len(lines)-1 else (255,255,255)
        draw.text((left-bbox[0],y-bbox[1]),line,font=f,fill=color)
        y += bbox[3]-bbox[1]+gap
    footer = 'adiyamannews.com'
    ff = font(30)
    draw.line((48,height-38, w-ff.getlength(footer)-70,height-38),fill=(220,175,175),width=2)
    draw.text((w-48,height-21),footer,font=ff,anchor='rs',fill='white')
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, quality=93, optimize=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, help='Önizlenecek RSS haber sayısı')
    args = ap.parse_args()
    cfg = json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
    count = args.count if args.count is not None else cfg['preview_count']
    if not 1 <= count <= 10:
        ap.error('count 1-10 olmalı')
    output = ROOT/'output'
    output.mkdir(exist_ok=True)
    items = read_feed(fetch(cfg['rss_url'], 8_000_000), cfg['rss_url'])
    LOG.info('RSS: %d haber bulundu. Test modu; yayın yapılmayacak.', len(items))
    report = []
    for item in items[:count]:
        result = dict(item)
        try:
            photo, source = photo_for(item)
            result['photo_url'] = source
            result['files'] = []
            for h in cfg['formats']:
                name = f"{item['id']}-1080x{h}.jpg"
                render(photo, item['title'], h, output/name, cfg['highlight_last_line'])
                result['files'].append(name)
            result['status'] = 'ok'
            LOG.info('Hazır: %s', item['title'])
        except Exception as exc:
            result['status'] = 'error'
            result['error'] = str(exc)
            LOG.error('%s: %s', item['title'], exc)
        report.append(result)
    (output/'rapor.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if any(r['status'] != 'ok' for r in report):
        raise SystemExit('Bazı haberler hazırlanamadı. Raporu inceleyin.')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    main()
