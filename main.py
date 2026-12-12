import asyncio
import glob
import json
import os
import subprocess

import edge_tts
import requests
from PIL import Image, ImageDraw, ImageFont

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PEXELS_KEY = os.environ["PEXELS_API_KEY"]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
VOICE = os.environ.get("VOICE", "hi-IN-MadhurNeural")
NICHE = os.environ.get("NICHE", "रोचक और हैरान करने वाले तथ्य (amazing facts)")
PRIVACY = os.environ.get("PRIVACY", "public")
HISTORY = "used_topics.txt"
WORK = "work"
W, H = 1080, 1920


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path])
    return float(out.strip())


def make_script():
    used = []
    if os.path.exists(HISTORY):
        used = open(HISTORY, encoding="utf-8").read().splitlines()[-60:]
    prompt = f"""तुम एक YouTube Shorts स्क्रिप्ट राइटर हो। विषय: {NICHE}.
एक नया, सच्चा और दिलचस्प टॉपिक चुनो और 30-40 सेकंड की शॉर्ट स्क्रिप्ट लिखो।
इन टॉपिक्स को दोबारा मत चुनना: {used}
सिर्फ़ JSON लौटाओ, इस रूप में:
{{"topic": "छोटा टॉपिक नाम",
 "title": "हिंदी टाइटल (60 अक्षर तक, अंत में #Shorts)",
 "description": "2-3 लाइन हिंदी विवरण + हैशटैग",
 "tags": ["tag1", "tag2"],
 "scenes": [
   {{"text": "हिंदी वाक्य (1-2 वाक्य, बोलने के लिए)", "keyword": "english pexels search word"}}
 ]}}
5 से 7 scenes रखो। पहला scene ज़ोरदार hook हो। आख़िरी scene में फ़ॉलो करने को कहो।
Keyword सरल अंग्रेज़ी में और visual हो (जैसे 'ocean', 'space', 'city')।"""
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        params={"key": GEMINI_KEY},
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=120)
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


async def tts(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def get_clip(keyword, path):
    r = requests.get(
        "https://api.pexels.com/videos/search",
        headers={"Authorization": PEXELS_KEY},
        params={"query": keyword, "orientation": "portrait", "per_page": 8},
        timeout=60)
    r.raise_for_status()
    videos = r.json().get("videos", [])
    if not videos:
        return False
    for v in videos:
        files = [f for f in v["video_files"] if f.get("height", 0) >= 1280]
        if not files:
            files = v["video_files"]
        files.sort(key=lambda f: abs(f.get("height", 0) - 1920))
        url = files[0]["link"]
        with requests.get(url, stream=True, timeout=120) as d:
            d.raise_for_status()
            with open(path, "wb") as fh:
                for chunk in d.iter_content(1 << 20):
                    fh.write(chunk)
        return True
    return False


def find_font():
    cands = (glob.glob("/usr/share/fonts/**/NotoSansDevanagari-Bold.ttf", recursive=True)
             + glob.glob("/usr/share/fonts/**/NotoSansDevanagari*.ttf", recursive=True)
             + glob.glob("/usr/share/fonts/**/Lohit-Devanagari.ttf", recursive=True))
    if not cands:
        raise RuntimeError("Devanagari font नहीं मिला (fonts-noto-core install करें)")
    return cands[0]


def caption_png(text, path):
    try:
        font = ImageFont.truetype(find_font(), 64, layout_engine=ImageFont.Layout.RAQM)
    except Exception:
        font = ImageFont.truetype(find_font(), 64)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) <= W - 160:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lh = 100
    total = lh * len(lines)
    y0 = int(H * 0.62) - total // 2
    d.rounded_rectangle((50, y0 - 30, W - 50, y0 + total + 10),
                        radius=30, fill=(0, 0, 0, 150))
    for i, line in enumerate(lines):
        tw = d.textlength(line, font=font)
        d.text(((W - tw) / 2, y0 + i * lh), line, font=font, fill="white",
               stroke_width=3, stroke_fill="black")
    img.save(path)


def build_scene(i, scene):
    base = f"{WORK}/s{i}"
    asyncio.run(tts(scene["text"], base + ".mp3"))
    dur = duration(base + ".mp3") + 0.4
    if not get_clip(scene["keyword"], base + "_clip.mp4"):
        get_clip("nature", base + "_clip.mp4")
    caption_png(scene["text"], base + "_cap.png")
    out = base + ".mp4"
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", base + "_clip.mp4",
         "-i", base + "_cap.png", "-i", base + ".mp3",
         "-filter_complex",
         f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
         f"crop={W}:{H},fps=30,setsar=1[v];[v][1:v]overlay=0:0[o]",
         "-map", "[o]", "-map", "2:a", "-af", "apad", "-t", f"{dur:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2", out])
    return out


def build_video(scenes):
    os.makedirs(WORK, exist_ok=True)
    parts = [build_scene(i, s) for i, s in enumerate(scenes)]
    with open(f"{WORK}/list.txt", "w") as fh:
        for p in parts:
            fh.write(f"file '{os.path.basename(p)}'\n")
    final = f"{WORK}/final.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", f"{WORK}/list.txt",
         "-c", "copy", final])
    return final


def upload(path, meta):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    yt = build("youtube", "v3", credentials=creds)
    title = meta["title"][:95]
    if "#Shorts" not in title:
        title += " #Shorts"
    body = {
        "snippet": {"title": title[:100],
                    "description": meta["description"] + "\n#Shorts",
                    "tags": meta.get("tags", []),
                    "categoryId": "27",
                    "defaultLanguage": "hi"},
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    print("Uploaded: https://youtube.com/shorts/" + resp["id"])


if __name__ == "__main__":
    meta = make_script()
    print("Topic:", meta["topic"])
    video = build_video(meta["scenes"])
    upload(video, meta)
    with open(HISTORY, "a", encoding="utf-8") as fh:
        fh.write(meta["topic"] + "\n")
