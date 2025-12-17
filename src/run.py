#!/usr/bin/env python
"""
Py3DTiles Conversion Tool - Main Entry Point

Converts LAS/LAZ point clouds to Cesium 3D Tiles format.
Supports:
- Single LAS/LAZ file
- Directory of LAZ files (from Galaxy collection input)

py3dtiles natively supports multiple input files, so no pre-merge is needed.
Designed for use in Galaxy workflows and standalone execution.
"""

import logging
import sys
from pathlib import Path

from parameters import Parameters
from converter import convert_las_to_3dtiles


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


def find_laz_files(directory: Path) -> list[Path]:
    """
    Find all LAZ/LAS files in a directory.
    
    Args:
        directory: Directory to search
        
    Returns:
        Sorted list of LAZ/LAS file paths
    """
    laz_files = list(directory.glob("*.laz")) + list(directory.glob("*.las"))
    laz_files += list(directory.glob("*.LAZ")) + list(directory.glob("*.LAS"))
    return sorted(set(laz_files))


def get_input_files(params: Parameters) -> list[Path]:
    """
    Get list of input files based on input type.
    
    Handles:
    - Single LAS/LAZ file: returns list with one file
    - Directory of files: returns all LAZ/LAS files in directory
    
    Args:
        params: Tool parameters
        
    Returns:
        List of input file paths
    """
    input_path = params.input_path
    
    # Case 1: Directory of LAZ files (from Galaxy collection)
    if input_path.is_dir():
        logger.info("Input is directory - finding LAZ files")
        laz_files = find_laz_files(input_path)
        
        if not laz_files:
            raise ValueError(f"No LAZ/LAS files found in directory: {input_path}")
        
        logger.info(f"Found {len(laz_files)} LAZ/LAS files")
        return laz_files
    
    # Case 2: Single LAS/LAZ file
    if input_path.suffix.lower() in ['.las', '.laz']:
        logger.info("Input is single file")
        return [input_path]
    
    raise ValueError(f"Unsupported input format: {input_path}")


def main():
    """Main entry point for the conversion tool."""
    try:
        # Parse command-line arguments
        params = Parameters.from_args()
        logger.info(f"Starting conversion with parameters: {params}")
        
        # Validate input exists
        if not params.input_path.exists():
            logger.error(f"Input not found: {params.input_path}")
            sys.exit(1)
        
        # Get list of input files (no merging needed - py3dtiles handles multiple files)
        input_files = get_input_files(params)
        logger.info(f"Processing {len(input_files)} file(s)...")
        
        # Run conversion directly (py3dtiles accepts multiple input files)
        logger.info(f"Converting to 3D Tiles...")
        tileset_json = convert_las_to_3dtiles(
            input_paths=input_files,
            output_dir=params.output_dir,
            extra_fields=params.extra_fields,
            srs_out=params.srs_out,
            overwrite=params.overwrite,
        )
        
        logger.info(f"Conversion completed successfully!")
        logger.info(f"Tileset written to: {tileset_json}")
        logger.info(f"Output directory: {params.output_dir}")
        
        # List output files for verification
        output_files = list(params.output_dir.rglob("*"))
        logger.info(f"Generated {len(output_files)} files in output directory")
        
        sys.exit(0)
        
    except Exception as e:
        logger.error(f"Conversion failed: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
