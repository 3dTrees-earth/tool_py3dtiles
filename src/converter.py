"""
Py3DTiles Converter Module

Converts LAS/LAZ point clouds to Cesium 3D Tiles format using py3dtiles.
Handles CRS detection, coordinate transformation, and post-processing.

Extracted from runner/workflow.py for reuse in both Galaxy tool and local runner.
"""

import json
import subprocess
import sys
from pathlib import Path
from shutil import which
from typing import Any, Dict, Optional

import laspy




def resolve_py3dtiles_executable() -> Path:
    """
    Find the py3dtiles executable in the current environment.
    
    Looks first in the same directory as the Python interpreter,
    then falls back to PATH search.
    """
    py3dtiles_exe = Path(sys.executable).with_name("py3dtiles")
    if py3dtiles_exe.exists():
        return py3dtiles_exe
    found = which("py3dtiles")
    if not found:
        raise RuntimeError("py3dtiles not found in venv or PATH")
    return Path(found)


def rewrite_child_tileset_uris_if_needed(tiles_dir: Path) -> bool:
    """
    Fix child tileset URIs in the main tileset.json if py3dtiles wrote them under points/.

    Some py3dtiles versions generate auxiliary tileset files (e.g., tileset.1.json)
    inside a 'points/' subfolder, while the main tileset.json may reference them as
    'tileset.N.json' (without the folder). This function rewrites those URIs to
    'points/tileset.N.json' when the corresponding file exists under tiles_dir/points/.

    Returns True when the file was modified, False otherwise.
    """
    main_tileset = tiles_dir / "tileset.json"
    points_dir = tiles_dir / "points"
    if not main_tileset.exists():
        return False
    try:
        with main_tileset.open("r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
    except Exception:
        return False

    modified: bool = False

    def maybe_fix_uri(obj: Dict[str, Any]) -> None:
        nonlocal modified
        if not isinstance(obj, dict):
            return
        uri_val = obj.get("uri")
        if isinstance(uri_val, str):
            # Only fix bare tileset.N.json (no path). Leave other URIs untouched.
            if uri_val.startswith("tileset.") and uri_val.endswith(".json") and "/" not in uri_val:
                candidate = points_dir / uri_val
                try:
                    if candidate.exists() and candidate.is_file():
                        obj["uri"] = f"points/{uri_val}"
                        modified = True
                except Exception:
                    # Best-effort; ignore FS errors
                    pass

    def walk(node: Dict[str, Any]) -> None:
        if not isinstance(node, dict):
            return
        content = node.get("content")
        if isinstance(content, dict):
            maybe_fix_uri(content)
        contents = node.get("contents")
        if isinstance(contents, list):
            for c in contents:
                if isinstance(c, dict):
                    maybe_fix_uri(c)
        children = node.get("children")
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    walk(child)

    try:
        walk(data.get("root", {}))
    except Exception:
        # Do not block workflow on traversal issues
        return False

    if modified:
        try:
            with main_tileset.open("w", encoding="utf-8") as f:
                # Keep compact single-line JSON similar to generator output
                json.dump(data, f, separators=(",", ":"))
        except Exception:
            return False
    return modified


def normalize_sub_tileset_uris_in_points(tiles_dir: Path) -> int:
    """
    Normalize URIs inside sub-tileset JSONs located under tiles_dir/points.

    Some generated sub-tileset files (stored under the 'points/' folder) may
    incorrectly prefix their content URIs with 'points/'. Because those JSON
    files already live inside 'points/', such URIs resolve to 'points/points/...'
    at runtime and fail to load. This function strips that redundant prefix when
    the targeted file exists relative to the sub-tileset location.

    Returns the number of files modified.
    """
    points_dir = tiles_dir / "points"
    if not points_dir.exists() or not points_dir.is_dir():
        return 0

    def fix_uris_in_data(data: Dict[str, Any]) -> bool:
        modified_local = False

        def maybe_fix(obj: Dict[str, Any]) -> None:
            nonlocal modified_local
            if not isinstance(obj, dict):
                return
            uri_val = obj.get("uri")
            if isinstance(uri_val, str) and uri_val.startswith("points/"):
                trimmed = uri_val[len("points/") :]
                candidate = points_dir / trimmed
                try:
                    if candidate.exists() and candidate.is_file():
                        obj["uri"] = trimmed
                        modified_local = True
                except Exception:
                    pass

        def walk(node: Dict[str, Any]) -> None:
            if not isinstance(node, dict):
                return
            content = node.get("content")
            if isinstance(content, dict):
                maybe_fix(content)
            contents = node.get("contents")
            if isinstance(contents, list):
                for c in contents:
                    if isinstance(c, dict):
                        maybe_fix(c)
            children = node.get("children")
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict):
                        walk(child)

        try:
            walk(data.get("root", {}))
        except Exception:
            return False
        return modified_local

    modified_count = 0
    for ts_file in points_dir.glob("tileset.*.json"):
        try:
            with ts_file.open("r", encoding="utf-8", errors="ignore") as f:
                data = json.load(f)
        except Exception:
            continue
        if fix_uris_in_data(data):
            try:
                with ts_file.open("w", encoding="utf-8") as f:
                    json.dump(data, f, separators=(",", ":"))
                modified_count += 1
            except Exception:
                # If we can't write, skip but do not fail the workflow
                pass
    return modified_count


def decompress_laz_to_las(input_path: Path, output_dir: Path, logger) -> Path:
    """
    Decompress a LAZ file to LAS format.
    
    Uses laspy.read() which loads the entire file at once (more reliable than streaming).
    
    Args:
        input_path: Path to LAZ file
        output_dir: Directory to write LAS file
        logger: Logger instance
        
    Returns:
        Path to decompressed LAS file
    """
    import time
    
    output_path = output_dir / (input_path.stem + ".las")
    
    if input_path.suffix.lower() == '.las':
        # Already LAS, no decompression needed
        return input_path
    
    start_time = time.time()
    size_mb = input_path.stat().st_size / (1024 * 1024)
    logger.info(f"  Decompressing {input_path.name} ({size_mb:.1f} MB)...")
    
    try:
        # Read entire LAZ file (laspy handles decompression via laszip)
        las_data = laspy.read(input_path)
        
        # Write as uncompressed LAS
        las_data.write(output_path)
        
        elapsed = time.time() - start_time
        output_size_mb = output_path.stat().st_size / (1024 * 1024)
        logger.info(f"    ✓ Decompressed to {output_path.name} ({output_size_mb:.1f} MB) in {elapsed:.1f}s")
        
        return output_path
        
    except Exception as e:
        logger.error(f"Failed to decompress {input_path}: {e}")
        raise RuntimeError(f"LAZ decompression failed: {e}")


def convert_las_to_3dtiles(
    input_paths: list[Path],
    output_dir: Path,
    extra_fields: Optional[str] = None,
    srs_out: Optional[str] = "4978",
    overwrite: bool = False,
) -> Path:
    """
    Convert LAS/LAZ point cloud(s) to Cesium 3D Tiles format.
    
    LAZ files are first decompressed to LAS for reliable py3dtiles processing.
    py3dtiles natively supports multiple input files - no pre-merge needed!
    
    Args:
        input_paths: List of paths to input LAS or LAZ files
        output_dir: Directory where tiles will be written
        extra_fields: Comma-separated list of extra fields to include (e.g., "PredInstance")
        srs_out: Output CRS EPSG code (default: "4978" for ECEF, None to preserve original)
        overwrite: If True, clear output directory before conversion
        
    Returns:
        Path to the generated tileset.json file
        
    Raises:
        RuntimeError: If conversion fails or py3dtiles is not found
    """
    import logging
    import tempfile
    logger = logging.getLogger(__name__)
    
    if not input_paths:
        raise ValueError("No input files provided")
    
    # Log input files
    logger.info(f"Converting {len(input_paths)} file(s) to 3D Tiles...")
    for i, p in enumerate(input_paths, 1):
        size_mb = p.stat().st_size / (1024 * 1024) if p.exists() else 0
        logger.info(f"  Input {i}: {p.name} ({size_mb:.1f} MB)")
    
    # Ensure output directory exists
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # Clear output directory if overwrite requested
    if overwrite:
        import shutil
        if output_dir.exists():
            shutil.rmtree(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
    
    # Decompress LAZ files to LAS for reliable py3dtiles processing
    # Use a temp directory for decompressed files
    with tempfile.TemporaryDirectory(prefix="py3dtiles_las_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        
        # Decompress any LAZ files
        decompressed_paths = []
        has_laz = any(p.suffix.lower() == '.laz' for p in input_paths)
        
        if has_laz:
            logger.info("Decompressing LAZ files to LAS...")
        
        for input_path in input_paths:
            if input_path.suffix.lower() == '.laz':
                las_path = decompress_laz_to_las(input_path, tmp_path, logger)
                decompressed_paths.append(las_path)
            else:
                decompressed_paths.append(input_path)
        
        # Use decompressed files for conversion
        files_for_conversion = decompressed_paths
        
        # Detect CRS from first input file
        has_crs = False
        first_file = files_for_conversion[0]
        try:
            las_obj = laspy.read(first_file)
            try:
                crs = las_obj.header.parse_crs()
                has_crs = bool(crs)
                logger.info(f"CRS detected: {crs}" if has_crs else "No CRS in input file")
            except Exception:
                pass
        except Exception as e:
            logger.warning(f"Could not read CRS from {first_file}: {e}")
        
        # Find py3dtiles executable
        py3dtiles_exe = resolve_py3dtiles_executable()
        logger.info(f"Using py3dtiles: {py3dtiles_exe}")
        
        # Build py3dtiles command
        cmd = [
            str(py3dtiles_exe),
            "convert",
            "--out",
            str(output_dir),
        ]
        
        # Transform to ECEF only if file has CRS metadata
        if has_crs and srs_out:
            # Transform to ECEF (EPSG:4978) for proper Cesium camera controls.
        # Even without a basemap, Cesium's 3D scene and camera rotation require ECEF coordinates
        # to work correctly. Without this, large UTM coordinates (~500k, ~5M) cause the camera
        # to rotate around Earth's center instead of the point cloud center.
            cmd += ["--srs_out", srs_out]
            cmd += ["--pyproj-always-xy"]  # Ensure axis order is always X,Y (East,North)
        # If file has no CRS: keep original coordinates without transformation.
        # This assumes coordinates are already in local/relative system suitable for visualization.
        
        # Add extra fields if specified
        if extra_fields:
            cmd += ["--extra-fields", extra_fields]
        
        # Add verbose flag for progress output
        cmd.append("--verbose")
        
        # Add decompressed LAS files as final arguments
        for p in files_for_conversion:
            cmd.append(str(p))
        
        logger.info(f"Running: {' '.join(cmd[:6])}... [{len(files_for_conversion)} files]")
        
        # Run py3dtiles conversion
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        
        # Write log file
        log_file = output_dir / "tiles_log.txt"
        log_file.write_text(proc.stdout)
        
        # Check for errors
        if proc.returncode != 0:
            logger.error(f"py3dtiles output:\n{proc.stdout}")
            raise RuntimeError(f"tiles conversion (py3dtiles) failed with exit code {proc.returncode}; see tiles_log.txt")
        
        tileset_json = output_dir / "tileset.json"
        if not tileset_json.exists():
            raise RuntimeError("tiles conversion did not produce tileset.json")
        
        # Post-process: fix potential URI issues in tileset structure
        try:
            modified_main = rewrite_child_tileset_uris_if_needed(output_dir)
            normalized_count = normalize_sub_tileset_uris_in_points(output_dir)
        except Exception:
            # URI fixes are best-effort; don't fail the conversion if they don't work
            pass
        
        return tileset_json

