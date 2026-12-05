#!/usr/bin/env python3
"""Prepare and launch dashboard_layers.py on a machine with the CCTV images.

Typical full run (from the repository root):
    python -m pip install -r requirements.txt requests
    python run_dashboard_layers.py --images "D:/cctv_images"

Use already processed counts instead of the image archive:
    python run_dashboard_layers.py --counts-only

Optional API collectors are opt-in because they need network access and can take
time. Select any of --collect-context, --collect-pm25, --collect-traffy, or
--collect-transit. Generated data stays local; this script never stages, commits,
or pushes files to GitHub.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
COORDS = ROOT / "api/camera_coordinates.csv"
COUNTS = ROOT / "data/silver/counts.parquet"
GOLD = ROOT / "data/gold"


def run(cmd: list[str], *, dry_run: bool = False, optional: bool = False) -> bool:
    shown = [str(part) for part in cmd]
    print("\n$ " + subprocess.list2cmdline(shown), flush=True)
    if dry_run:
        return True
    result = subprocess.run(cmd, cwd=ROOT, check=False)
    if result.returncode == 0:
        return True
    message = f"Command failed with exit code {result.returncode}: {subprocess.list2cmdline(shown)}"
    if optional:
        print(f"[warning] {message}. Continuing without this optional layer.", file=sys.stderr)
        return False
    raise SystemExit(message)


def check_camera_id_coverage(*, dry_run: bool = False, allow_unmatched: bool = False) -> None:
    if dry_run:
        print("\n[preflight] After counts exist, compare exact camera_id values with api/camera_coordinates.csv.")
        return
    if not COUNTS.exists():
        raise SystemExit(f"Counts file not found: {COUNTS}. Run the image pipeline first or supply existing counts.")
    if not COORDS.exists():
        raise SystemExit(f"Camera coordinates not found: {COORDS}")

    camera_rows = pd.read_csv(COORDS, dtype={"camera_id": str}, encoding="utf-8-sig")
    if "camera_id" not in camera_rows.columns:
        raise SystemExit("api/camera_coordinates.csv must have a camera_id column")
    camera_ids = camera_rows["camera_id"].dropna().astype(str).str.strip()
    duplicate_ids = sorted(camera_ids[camera_ids.duplicated()].unique().tolist())
    if duplicate_ids:
        raise SystemExit(f"Duplicate camera IDs in api/camera_coordinates.csv: {duplicate_ids[:20]}")

    count_rows = pd.read_parquet(COUNTS, columns=["camera_id"])
    count_ids = set(count_rows["camera_id"].dropna().astype(str).str.strip())
    coordinate_ids = set(camera_ids)
    matched = count_ids & coordinate_ids
    counts_without_coordinates = sorted(count_ids - coordinate_ids)
    unused_coordinates = sorted(coordinate_ids - count_ids)
    print("\nCamera ID preflight (exact trimmed strings; no digit extraction):")
    print(f"  IDs in counts: {len(count_ids)}")
    print(f"  IDs in coordinates: {len(coordinate_ids)}")
    print(f"  exact matches: {len(matched)}")
    print(f"  count IDs without coordinates: {counts_without_coordinates[:20]}")
    print(f"  coordinate IDs not present in counts: {unused_coordinates[:20]}")
    if counts_without_coordinates and not allow_unmatched:
        raise SystemExit(
            "Not all count camera IDs have an exact coordinate match. Review the IDs; "
            "use --allow-unmatched-cameras only if the partial map is intentional."
        )
    if not matched:
        raise SystemExit("No exact camera ID matches. Refusing to build a misleading camera map.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build local data for dashboard_layers.py, then launch it.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--images", type=Path, help="Local camera image directory; this script does not download images")
    source.add_argument("--counts-only", action="store_true", help="Use an existing data/silver/counts.parquet")
    parser.add_argument("--every-minutes", type=int, default=10, help="Sample at most one image per camera per N minutes (0 means all images)")
    parser.add_argument("--limit", type=int, default=0, help="Limit YOLO images for a quick trial")
    parser.add_argument("--model", default="yolov8n.pt")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--skip-weather", action="store_true", help="Do not fetch/join weather")
    parser.add_argument("--collect-context", action="store_true", help="Fetch district boundaries, roads and POIs")
    parser.add_argument("--collect-pm25", action="store_true")
    parser.add_argument("--collect-traffy", action="store_true")
    parser.add_argument("--collect-transit", action="store_true", help="Fetch and process the GTFS feed")
    parser.add_argument("--allow-unmatched-cameras", action="store_true", help="Continue when some counts camera IDs lack exact coordinate matches")
    parser.add_argument("--no-launch", action="store_true", help="Prepare data but do not start Streamlit")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without running them")
    args = parser.parse_args()

    if args.every_minutes < 0 or args.limit < 0:
        parser.error("--every-minutes and --limit must be non-negative")
    if args.images and not args.dry_run and not args.images.exists():
        parser.error(f"Image directory does not exist: {args.images}")

    py = sys.executable
    if args.images:
        core = [
            py, "run_pipeline.py", "--images", str(args.images),
            "--every-minutes", str(args.every_minutes), "--model", args.model,
            "--imgsz", str(args.imgsz), "--device", args.device,
            "--skip", "gold,weather,api",
        ]
        if args.limit:
            core += ["--limit", str(args.limit)]
        run(core, dry_run=args.dry_run)
    else:
        print("Using existing data/silver/counts.parquet")

    check_camera_id_coverage(dry_run=args.dry_run, allow_unmatched=args.allow_unmatched_cameras)
    run([
        py, "build_gold.py", "--counts", str(COUNTS), "--out", str(GOLD),
        "--locations", str(COORDS),
    ], dry_run=args.dry_run)

    if not args.skip_weather:
        run([py, "fetch_weather.py", "--gold", str(GOLD)], dry_run=args.dry_run, optional=True)

    if args.collect_context:
        run([
            py, "api/collect_additional_data.py", "--cameras", str(COORDS),
            "--out", "additional_data", "--only", "district",
        ], dry_run=args.dry_run, optional=True)
        run([
            py, "api/collect_additional_data.py", "--cameras", str(COORDS),
            "--out", "additional_data", "--only", "osm",
        ], dry_run=args.dry_run, optional=True)
    if args.collect_pm25:
        run([py, "api/collect_pm25.py"], dry_run=args.dry_run, optional=True)
    if args.collect_traffy:
        run([py, "api/collect_traffy.py"], dry_run=args.dry_run, optional=True)
    if args.collect_transit:
        run([py, "api/collect_public_transport.py"], dry_run=args.dry_run, optional=True)

    run([py, "api/build_silver_api.py"], dry_run=args.dry_run, optional=True)

    if not args.no_launch:
        run([py, "-m", "streamlit", "run", "dashboard_layers.py"], dry_run=args.dry_run)
    else:
        print("\nData preparation complete. Start the dashboard with: python -m streamlit run dashboard_layers.py")
    print("\nGenerated image/count/gold/API outputs are local data; review Git status before pushing code.")


if __name__ == "__main__":
    main()
