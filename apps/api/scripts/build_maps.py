"""Makes the maps the agent draws with (harness/maps), from Natural Earth,
which is public domain. Run again only to renew them:

    pip install geopandas && python scripts/build_maps.py

Borders are those of Natural Earth's edition for India, which shows them the
way the Government of India does. A map of India with other borders may not be
published in India.
"""

import warnings
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely

HOME = "https://naciscdn.org/naturalearth/10m/cultural/"
OUT = Path(__file__).resolve().parent.parent / "harness" / "maps"
NAMES = {"Andaman and Nicobar": "Andaman and Nicobar Islands"}
UNION_TERRITORIES = {
    "Andaman and Nicobar Islands", "Chandigarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi",
    "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry",
}


def lighter(frame: gpd.GeoDataFrame, degrees: float) -> gpd.GeoDataFrame:
    """Fewer points, and neighbours still share the same line."""
    frame = frame.copy()
    frame["geometry"] = shapely.coverage_simplify(frame.geometry.values, degrees)
    frame["geometry"] = shapely.set_precision(frame.geometry.values, 0.0005)
    return frame[~frame.geometry.is_empty]


def main() -> None:
    warnings.filterwarnings("ignore")
    countries = gpd.read_file(HOME + "ne_10m_admin_0_countries_ind.zip")
    parts = gpd.read_file(HOME + "ne_10m_admin_1_states_provinces.zip")[["name", "admin", "geometry"]]
    india = countries[countries.ADMIN == "India"][["geometry"]]

    inside = gpd.overlay(parts, india, how="intersection", keep_geom_type=True).explode(ignore_index=True)
    inside["name"] = inside.name.replace(NAMES)
    states = inside[inside.admin == "India"].dissolve("name")[["geometry"]]
    for piece in inside[inside.admin != "India"].itertuples():
        # Azad Kashmir belongs to Jammu and Kashmir, the rest of the north to
        # Ladakh, and small strips further east to the state they touch most.
        touching = states.geometry.intersection(piece.geometry.boundary.buffer(0.002)).area
        to = {"Azad Kashmir": "Jammu and Kashmir", "Northern Areas": "Ladakh", "Kashmir": "Ladakh"}.get(piece.name)
        if to is None:
            to = "Ladakh" if piece.geometry.centroid.y > 33.5 and piece.geometry.centroid.x < 82 else touching.idxmax()
        states.loc[to, "geometry"] = states.loc[to, "geometry"].union(piece.geometry)
    states = states.reset_index()
    states["kind"] = ["union territory" if n in UNION_TERRITORIES else "state" for n in states.name]
    assert len(states) == 36 and (states.kind == "state").sum() == 28, sorted(states.name)
    # Slivers from laying one map over the other.
    states["geometry"] = states.geometry.buffer(0.0015).buffer(-0.0015)

    world = countries[["ADMIN", "ISO_A3_EH", "CONTINENT", "geometry"]].rename(
        columns={"ADMIN": "name", "ISO_A3_EH": "iso3", "CONTINENT": "continent"}
    )
    OUT.mkdir(exist_ok=True)
    # About 900 metres: nothing the eye can see on a page.
    states["geometry"] = shapely.set_precision(states.geometry.simplify(0.008).values, 0.0005)
    for name, frame in (("india-states", states), ("world", lighter(world, 0.03))):
        path = OUT / f"{name}.geojson"
        path.unlink(missing_ok=True)
        gpd.GeoDataFrame(pd.DataFrame(frame), crs=4326).to_file(path, driver="GeoJSON", COORDINATE_PRECISION=3)
        print(path.name, len(frame), path.stat().st_size // 1024, "KB", frame.total_bounds.round(2))


if __name__ == "__main__":
    main()
