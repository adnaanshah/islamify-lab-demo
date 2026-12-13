import os

os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"

import base64
import gc
import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import torch
from diffusers import LTXPipeline
from diffusers.utils import export_to_video
from kaggle_secrets import UserSecretsClient

REPO = os.environ.get("MAIN_REPO", "adnaanzshah/Islamify")
BRANCH = os.environ.get("GITHUB_BRANCH", "main")
GITHUB_TOKEN = UserSecretsClient().get_secret("GITHUB_TOKEN")

WEEKLY_LIMIT_MIN = 1800.0  # 30 hrs/week
SOFT_CAP_MIN = WEEKLY_LIMIT_MIN * 0.75  # 75% soft cap = 1350 min
MAX_CLIPS_PER_RUN = 3
MAX_CACHED_BROLL = 6  # FIFO cap to avoid overcrowding GitHub storage
CLIP_NUM_FRAMES = 61  # 61 frames @ 24 fps = ~2.54 seconds (ideal loopable segment)
CLIP_FPS = 24

out_dir = Path("/kaggle/working/broll_clips")
out_dir.mkdir(parents=True, exist_ok=True)


def gh_api(method: str, path: str, payload: dict = None):
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    data = json.dumps(payload).encode("utf-8") if payload else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "Islamify-Kaggle-Worker",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_get_file(path: str):
    try:
        return gh_api("GET", f"{path}?ref={BRANCH}")
    except Exception:
        return None


def gh_put_file(remote_path: str, raw_bytes: bytes, message: str):
    existing = gh_get_file(remote_path)
    payload = {
        "message": message,
        "content": base64.b64encode(raw_bytes).decode("ascii"),
        "branch": BRANCH,
    }
    if existing and existing.get("sha"):
        payload["sha"] = existing["sha"]
    return gh_api("PUT", remote_path, payload)


def gh_list_existing_mp4_names() -> set:
    listing = gh_get_file("assets/broll")
    if not isinstance(listing, list):
        return set()
    return {
        str(f.get("name", "")).removesuffix(".mp4").lower()
        for f in listing
        if str(f.get("name", "")).endswith(".mp4")
    }


def gh_prune_broll_fifo(max_keep: int = MAX_CACHED_BROLL):
    listing = gh_get_file("assets/broll")
    if not isinstance(listing, list):
        return
    mp4s = [f for f in listing if str(f.get("name", "")).endswith(".mp4")]
    if len(mp4s) <= max_keep:
        return
    for item in mp4s[: len(mp4s) - max_keep]:
        try:
            gh_api(
                "DELETE",
                item["path"],
                {
                    "message": f"FIFO prune excess broll clip: {item['name']}",
                    "sha": item["sha"],
                    "branch": BRANCH,
                },
            )
            print(f"Pruned {item['name']} (FIFO cap={max_keep})")
        except Exception as exc:
            print(f"Prune skipped for {item.get('name')}: {exc}")


# 1. Load weekly Kaggle quota from GitHub
now = datetime.now(timezone.utc)
days_since_sat = (now.weekday() - 5) % 7
week_start = (now - timedelta(days=days_since_sat)).replace(
    hour=0, minute=0, second=0, microsecond=0
)

quota = {
    "week_start_utc": week_start.isoformat(),
    "gpu_minutes_used": 0.0,
    "gpu_minutes_limit": WEEKLY_LIMIT_MIN,
    "clips_generated_week": 0,
    "last_run_utc": now.isoformat(),
}
remote_q = gh_get_file("assets/broll/kaggle_quota.json")
if remote_q and remote_q.get("content"):
    loaded = json.loads(base64.b64decode(remote_q["content"]).decode("utf-8"))
    if loaded.get("week_start_utc") == week_start.isoformat():
        quota = loaded

if quota["gpu_minutes_used"] >= SOFT_CAP_MIN:
    print(
        f"SKIPPING: Kaggle GPU at {quota['gpu_minutes_used']:.1f}/{WEEKLY_LIMIT_MIN:.0f} min (>= 75% soft cap)."
    )
    raise SystemExit(0)

# 2. Load prompt queue and sync any already-existing .mp4 files as used
prompts_data = []
remote_p = gh_get_file("assets/broll/broll_prompts.json")
if remote_p and remote_p.get("content"):
    prompts_data = json.loads(base64.b64decode(remote_p["content"]).decode("utf-8"))

existing_mp4s = gh_list_existing_mp4_names()
for p in prompts_data:
    safe_n = re.sub(r"[^a-z0-9_]+", "_", str(p.get("name", "")).lower()).strip("_")
    if safe_n in existing_mp4s:
        p["used"] = True

pending = [p for p in prompts_data if not p.get("used")]
if not pending:
    for p in prompts_data:
        p["used"] = False
    pending = list(prompts_data)

batch = pending[:MAX_CLIPS_PER_RUN]
if not batch:
    print("No prompts found in assets/broll/broll_prompts.json. Exiting cleanly.")
    raise SystemExit(0)

# 3. Generate ~2.5s loopable clips with LTX-Video
t0 = time.time()
gc.collect()
torch.cuda.empty_cache()

pipe = LTXPipeline.from_pretrained("Lightricks/LTX-Video", dtype=torch.bfloat16)
pipe.enable_sequential_cpu_offload()
pipe.vae.enable_tiling()

neg = "text, watermark, logo, letters, people, faces, hands, fast motion, shaky camera, low quality, blurry"
generated = 0

for item in batch:
    if quota["gpu_minutes_used"] + ((time.time() - t0) / 60.0) >= SOFT_CAP_MIN:
        print("Reached 75% soft cap mid-run; stopping cleanly.")
        break
    raw_name = str(item.get("name", f"broll_{int(time.time())}"))
    safe_name = re.sub(r"[^a-z0-9_]+", "_", raw_name.lower()).strip("_") or "broll_clip"
    prompt = str(item.get("prompt", "")).strip()
    if not prompt:
        item["used"] = True
        continue

    print(
        f"Generating {safe_name} ({CLIP_NUM_FRAMES}f @ {CLIP_FPS}fps): {prompt[:60]}..."
    )
    frames = pipe(
        prompt=prompt,
        negative_prompt=neg,
        width=448,
        height=768,
        num_frames=CLIP_NUM_FRAMES,
        num_inference_steps=20,
        guidance_scale=3.0,
    ).frames[0]
    local_mp4 = out_dir / f"{safe_name}.mp4"
    export_to_video(frames, str(local_mp4), fps=CLIP_FPS)

    gh_put_file(
        f"assets/broll/{safe_name}.mp4",
        local_mp4.read_bytes(),
        f"Add Kaggle-generated broll clip: {safe_name}.mp4",
    )
    item["used"] = True
    item["last_generated_utc"] = datetime.now(timezone.utc).isoformat()
    generated += 1
    print(f"Pushed assets/broll/{safe_name}.mp4 to GitHub")
    gc.collect()
    torch.cuda.empty_cache()

# 4. Enforce FIFO cap, save updated prompt queue & quota report
gh_prune_broll_fifo(max_keep=MAX_CACHED_BROLL)

gh_put_file(
    "assets/broll/broll_prompts.json",
    json.dumps(prompts_data, indent=2).encode("utf-8"),
    f"Mark {generated} broll prompt(s) as used",
)

elapsed_min = round((time.time() - t0) / 60.0, 2)
quota["gpu_minutes_used"] = round(quota["gpu_minutes_used"] + elapsed_min, 2)
quota["clips_generated_week"] = int(quota.get("clips_generated_week", 0)) + generated
quota["last_run_utc"] = datetime.now(timezone.utc).isoformat()

gh_put_file(
    "assets/broll/kaggle_quota.json",
    json.dumps(quota, indent=2).encode("utf-8"),
    f"Update Kaggle GPU quota ({quota['gpu_minutes_used']}/{int(WEEKLY_LIMIT_MIN)} min)",
)
print("Done. Updated kaggle_quota.json & broll_prompts.json.")
