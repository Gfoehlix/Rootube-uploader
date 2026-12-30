"""Upload the day's Shorts to YouTube (Data API v3) and schedule them.

    python scripts/upload_youtube.py fertige_reels/upload_plan.json [--dry-run]

upload_plan.json (written by Claude, see CLAUDE.md):
    {"date": "2026-12-18",
     "videos": [
       {"name": "sugar", "slot": "23:00",
        "title": "Does Sugar Really Make Kids Hyper? 🍭 #shorts",
        "description": "...english description + hashtags...",
        "tags": ["sugar", "myths", "mythbusting", "science", "funfacts", "shorts"]}
     ]}

Files are taken from fertige_reels/<name>.mp4 and fertige_reels/<name>_thumbnail.jpg.
Times are Austrian time (Europe/Vienna) on "date"; summer/winter time is handled here.
A slot that is already less than 20 minutes away is moved to now + 30 min (+ 1 h per further video).

Credentials come only from environment variables (GitHub Secrets), never from files:
    YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
Optional: MADE_FOR_KIDS=true (default false).

Writes fertige_reels/upload_result.json with the video ids and links.
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

VIENNA = ZoneInfo('Europe/Vienna')
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'fertige_reels'


def plan_times(plan):
    """Return a UTC publish time for every video, in plan order."""
    day = dt.date.fromisoformat(plan['date'])
    now = dt.datetime.now(dt.timezone.utc)
    times, bump = [], 0
    for v in plan['videos']:
        h, m = map(int, v['slot'].split(':'))
        t = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=VIENNA).astimezone(dt.timezone.utc)
        if t < now + dt.timedelta(minutes=20):
            t = (now + dt.timedelta(minutes=30 + 60 * bump)).replace(second=0, microsecond=0)
            bump += 1
            print(f"  {v['name']}: slot {v['slot']} is too close or past, moved to {t.astimezone(VIENNA):%H:%M} Vienna")
        times.append(t)
    return times


def youtube_client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    missing = [k for k in ('YT_CLIENT_ID', 'YT_CLIENT_SECRET', 'YT_REFRESH_TOKEN') if not os.environ.get(k)]
    if missing:
        sys.exit('missing secrets: ' + ', '.join(missing))
    creds = Credentials(None, refresh_token=os.environ['YT_REFRESH_TOKEN'],
                        client_id=os.environ['YT_CLIENT_ID'], client_secret=os.environ['YT_CLIENT_SECRET'],
                        token_uri='https://oauth2.googleapis.com/token',
                        scopes=['https://www.googleapis.com/auth/youtube.upload',
                                'https://www.googleapis.com/auth/youtube'])
    return build('youtube', 'v3', credentials=creds, cache_discovery=False)


def upload(yt, v, publish_at):
    from googleapiclient.http import MediaFileUpload
    mp4 = OUT / f"{v['name']}.mp4"
    body = {
        'snippet': {'title': v['title'][:100], 'description': v['description'][:5000],
                    'tags': v.get('tags', []), 'categoryId': '27', 'defaultLanguage': 'en',
                    'defaultAudioLanguage': 'en'},
        # YouTube schedules only private videos: at publishAt it switches them to public by itself
        'status': {'privacyStatus': 'private', 'publishAt': publish_at.strftime('%Y-%m-%dT%H:%M:%SZ'),
                   'selfDeclaredMadeForKids': os.environ.get('MADE_FOR_KIDS', 'false').lower() == 'true'},
    }
    req = yt.videos().insert(part='snippet,status', body=body,
                             media_body=MediaFileUpload(str(mp4), mimetype='video/mp4', chunksize=8 * 1024 * 1024, resumable=True))
    resp, tries = None, 0
    while resp is None:
        try:
            status, resp = req.next_chunk()
            if status:
                print(f"  {v['name']}: {int(status.progress() * 100)} %")
        except Exception as e:  # network hiccup: retry the chunk a few times
            tries += 1
            if tries > 5:
                raise
            print(f"  {v['name']}: retry after error: {e}")
            time.sleep(5 * tries)
    vid = resp['id']
    thumb = OUT / f"{v['name']}_thumbnail.jpg"
    if thumb.exists():
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype='image/jpeg')).execute()
        except Exception as e:  # needs a phone-verified channel; the video stays fine without it
            print(f"  {v['name']}: thumbnail not set ({e})")
    return vid


def main():
    plan_path = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / 'upload_plan.json'
    dry = '--dry-run' in sys.argv
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    for v in plan['videos']:
        assert (OUT / f"{v['name']}.mp4").exists(), f"missing fertige_reels/{v['name']}.mp4"
        assert v['title'] and v['description'], f"{v['name']}: title/description empty"
    times = plan_times(plan)
    for v, t in zip(plan['videos'], times):
        print(f"{v['name']}: {t.astimezone(VIENNA):%Y-%m-%d %H:%M} Vienna ({t:%H:%MZ})  {v['title']}")
    if dry:
        return
    yt = youtube_client()
    results = []
    for v, t in zip(plan['videos'], times):
        vid = upload(yt, v, t)
        results.append({'name': v['name'], 'id': vid, 'url': f'https://youtube.com/shorts/{vid}',
                        'publishAt': t.isoformat(), 'title': v['title']})
        print(f"  uploaded {v['name']}: https://youtube.com/shorts/{vid}")
    (OUT / 'upload_result.json').write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding='utf-8')
    # history for later runs: which topic went out when
    log = OUT / 'upload_log.jsonl'
    with open(log, 'a', encoding='utf-8') as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
