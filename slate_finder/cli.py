#!/usr/bin/env python3
"""
Slate Finder CLI - Full pipeline for FCPXML slate detection and marker injection.
"""

import argparse
import sys
from pathlib import Path

from .pipeline import run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detect slates in FCPXML video clips and add markers (in-place, no duplicates)"
    )
    parser.add_argument("input", type=Path, help="Input FCPXML file")
    parser.add_argument("-o", "--output", type=Path, help="Output FCPXML (default: input_slatemarkers.fcpxml)")
    parser.add_argument("--media-root", type=Path, help="Root path for resolving media files")
    parser.add_argument("--method", choices=["audio", "visual", "both"], default="both",
                        help="Detection method: audio (clap sound), visual (frame analysis), or both (default: both)")
    parser.add_argument("--head-seconds", type=float, default=15.0, help="Seconds from start to search for head slate (default: 15)")
    parser.add_argument("--tail-seconds", type=float, default=0, help="Seconds from end to search for tail slate (default: 0, off)")
    parser.add_argument("--threshold-std", type=float, default=3.0, help="Onset strength threshold in std deviations (default: 3.0)")
    parser.add_argument("--no-ocr", action="store_true", help="Skip OCR scene/take reading")
    parser.add_argument("--api-key", type=str, default="",
                        help="OpenAI API key for Vision API slate reading (or set OPENAI_API_KEY env var)")
    parser.add_argument("--reject-ranges", action="store_true",
                        help="Detect Action/Cut speech and mark surrounding sections as Rejected")
    parser.add_argument("--whisper-model", choices=["tiny", "base", "small"], default="base",
                        help="Whisper model size for speech detection (default: base)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    
    args = parser.parse_args()
    
    input_path = args.input
    if not input_path.exists():
        print(f"Error: Input not found: {input_path}", file=sys.stderr)
        return 1
    
    # Handle .fcpxmld packages (directory with Info.fcpxml inside)
    if input_path.is_dir() and input_path.suffix == ".fcpxmld":
        fcpxml_in = input_path / "Info.fcpxml"
        if not fcpxml_in.exists():
            print(f"Error: No Info.fcpxml found in {input_path}", file=sys.stderr)
            return 1
        input_path = fcpxml_in
    elif input_path.suffix == ".fcpxmld" and input_path.exists():
        # Path might point to the folder
        p = Path(str(input_path))
        if p.is_dir():
            fcpxml_in = p / "Info.fcpxml"
            if fcpxml_in.exists():
                input_path = fcpxml_in
    
    output_path = args.output
    if not output_path:
        # If input was .fcpxmld/Info.fcpxml, output next to the package folder
        if input_path.name == "Info.fcpxml":
            base = input_path.parent.parent
            stem = input_path.parent.stem.replace(".fcpxmld", "")
        else:
            base = input_path.parent
            stem = input_path.stem
        output_path = base / f"{stem}_slatemarkers.fcpxml"
    
    def log(msg: str) -> None:
        print(msg)
    
    try:
        count = run_pipeline(
            input_path,
            output_path,
            media_root=args.media_root,
            method=args.method,
            head_seconds=args.head_seconds,
            tail_seconds=args.tail_seconds,
            threshold_std=args.threshold_std,
            read_metadata=not args.no_ocr,
            api_key=args.api_key,
            reject_ranges=args.reject_ranges,
            whisper_model=args.whisper_model,
            on_log=log,
        )
        print(f"Done. {count} markers added. Output: {output_path}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.verbose:
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())
