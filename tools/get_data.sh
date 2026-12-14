#!/usr/bin/env bash
# Download the public inputs for training/validation into data/ (gitignored). ~0.9 GB unpacked.
# FIRMS hotspots are fetched on demand by tools/firms.py (needs FIRMS_MAP_KEY in .env).
# Usage: tools/get_data.sh
set -e
cd "$(dirname "$0")/.."
mkdir -p data/gaveau data/reference data/admin
# Gaveau et al. annual burned-area maps, Indonesia (Zenodo 19104282, CC BY 4.0)
for y in 2019 2023; do
  f=data/gaveau/IDN_BurnedAreaAnnual_${y}_TTM.zip
  [ -f "$f" ] || curl -fL -o "$f" "https://zenodo.org/records/19104282/files/IDN_BurnedAreaAnnual_${y}_TTM.zip?download=1"
  [ -f "data/gaveau/IDN_BurnedAreaAnnual_${y}_TTM.tif" ] || unzip -o -d data/gaveau "$f"
done
# 2019 visually interpreted reference points (Gaveau et al. 2021, Zenodo 4551243)
f=data/reference/Reference_dataset.zip
[ -f "$f" ] || curl -fL -o "$f" "https://zenodo.org/records/4551243/files/Reference_dataset.zip?download=1"
[ -f data/reference/Reference_dataset.shp ] || unzip -o -d data/reference "$f"
# Natural Earth admin-1 (public domain), for province names
f=data/admin/ne_admin1.zip
[ -f "$f" ] || curl -fL -o "$f" "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_1_states_provinces.zip"
[ -f data/admin/ne_10m_admin_1_states_provinces.shp ] || unzip -o -d data/admin "$f"
echo "data ready"
