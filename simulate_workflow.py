import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

LAB_DIR = Path(__file__).resolve().parent
DATA_DIR = LAB_DIR / "data"
OUTPUTS_DIR = LAB_DIR / "outputs"
YT_OUTPUTS_DIR = LAB_DIR / "youtube" / "outputs"

DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
YT_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


def _banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(f"  [GH-SIM] {title}")
    print("=" * 72)


def _run_step(name: str, cmd: list[str], env: dict[str, str]) -> int:
    _banner(f"STEP: {name}")
    print(f"$ {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(LAB_DIR), env=env)
    print(f"-> exit={proc.returncode}")
    return proc.returncode


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Local GitHub Actions Workflow Simulator for IslamifyLab v2"
    )
    parser.add_argument("--count", type=int, default=1, help="Number of Shorts to simulate (-1 for dynamic buffer)")
    parser.add_argument("--force", action="store_true", help="Force run bypassing daily cap")
    parser.add_argument("--video-mode", type=str, choices=["native", "hybrid", "broll"], default="", help="Override VIDEO_MODE")
    parser.add_argument("--allow-upload", action="store_true", help="Simulate UPLOAD_TO_YOUTUBE=true (delivers to youtube/outputs/)")
    parser.add_argument("--with-gemini", action="store_true", help="Also simulate gemini_ideator.yml (requires GEMINI_API_KEY in .env)")
    parser.add_argument("--send-discord", action="store_true", help="Actually POST status payload to DISCORD_WEBHOOK_URL from .env")
    args = parser.parse_args()

    env = os.environ.copy()
    env["LOCAL_SIMULATION"] = "true"
    if args.video_mode:
        env["VIDEO_MODE_OVERRIDE"] = args.video_mode
    env["UPLOAD_TO_YOUTUBE_OVERRIDE"] = "true" if args.allow_upload else "false"

    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    _banner(f"IslamifyLab v2 Workflow Simulation Started ({started})")
    print(f"Sandbox root : {LAB_DIR}")
    print(f"Upload mode  : {'youtube/outputs/' if args.allow_upload else 'outputs/ (local only)'}")
    print(f"Outputs dir  : {OUTPUTS_DIR}")
    print(f"YT local dir : {YT_OUTPUTS_DIR}")

    py = sys.executable

    if args.with_gemini:
        _run_step("gemini_ideator.yml -> core.gemini_helper", [py, "-m", "core.gemini_helper"], env)

    runner_cmd = [py, "cloud_runner.py", "--count", str(args.count)]
    if args.force:
        runner_cmd.append("--force")

    rc = _run_step("islamify_engine.yml -> cloud_runner.py", runner_cmd, env)
    status = "OK" if rc == 0 else "ISSUE"
    summary = "Local workflow simulation completed cleanly" if rc == 0 else f"Local workflow simulation exited with code {rc}"

    discord_cmd = [
        py, "-m", "core.discord_reporter",
        "--section", "upload",
        "--status", status,
        "--summary", summary,
        "--trigger", "IslamifyLab Local Simulator",
    ]
    last_upload_json = DATA_DIR / "last_upload.json"
    if last_upload_json.exists():
        discord_cmd.extend(["--upload-json", str(last_upload_json)])
    if args.send_discord:
        discord_cmd.append("--send")

    _run_step("discord_reporter.py -> Unified Status", discord_cmd, env)

    _banner("Simulation Artifact Check")
    yt_files = sorted(YT_OUTPUTS_DIR.glob("*.mp4"))
    local_files = sorted(OUTPUTS_DIR.glob("*.mp4"))
    print(f"youtube/outputs/ ({len(yt_files)} file(s)): {[p.name for p in yt_files]}")
    print(f"outputs/         ({len(local_files)} file(s)): {[p.name for p in local_files]}")
    if last_upload_json.exists():
        print("\nLast upload packet (data/last_upload.json):")
        print(json.dumps(json.loads(last_upload_json.read_text(encoding="utf-8")), indent=2))


if __name__ == "__main__":
    main()
