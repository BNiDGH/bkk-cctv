DSDE — Additional Data Collection
=================================
Actual files included:
- population.csv: 50 districts, 2025 Thai-national registered population.
  Transcribed from BMA report table 3-1, pp. 40–41. Checked sums:
  5,319,580 total; 2,469,011 male; 2,850,569 female.
  This is a manual extraction, not an executed API/scraping script.
- camera_coordinates.csv: 100 camera IDs and coordinates from supplied cctv_info CSV.
  Not a new external source.
- collect_additional_data.py: API collector; syntax checked, network calls not tested
  successfully in ChatGPT. No weather/OSM/boundary results are included yet.
- DSDE_Additional_Data.ipynb: Google Colab workflow.

Run with internet:
  pip install requests
  python collect_additional_data.py
Or run each --only weather / --only osm / --only district.
For Colab: open notebook, upload the original dsde_additional_data.zip in first cell,
then execute the remaining cells.

Expected results (not yet collected):
 weather.csv: 100 × 168 hours = 16,800 rows if complete, local Asia/Bangkok time.
 road_info.csv: candidate motor-road OSM ways within 100 m of camera.
 poi.csv: OSM features within 500 m; not unique real-world places automatically.
 OSM historical snapshot: 2026-08-31 23:59:59 Bangkok time.
 districts.geojson and districts.csv: district names and polygons from ArcGIS layer;
 the layer metadata lists last edit in 2024. Verify names before spatial join.
 status_*.csv: per-camera/dataset status, row counts and failures.
 raw/: API JSON cache; rerun in same folder to reuse successful requests.
 If status is failed or partial, review and retry. Empty does not mean zero.
 OSM lacks some tags, and road candidates are not verified camera-facing roads.
 Weather is modeled reanalysis, not readings at the camera.

Sources:
 Population: https://webportal.bangkok.go.th/public/user_files_editor/130/BMA%20STATISTIC/BMA_Stat_68.pdf#page=44
 Weather: https://open-meteo.com/en/docs/historical-weather-api
 OSM: https://wiki.openstreetmap.org/wiki/Overpass_API/Overpass_QL
 OSM attribution: © OpenStreetMap contributors, https://www.openstreetmap.org/copyright
 Boundaries: https://services-ap1.arcgis.com/Vj9ZE9MksIWwjR1o/ArcGIS/rest/services/Bangkok_District_Boundaries_and_Data/FeatureServer/0
