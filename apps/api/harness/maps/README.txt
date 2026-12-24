Maps for drawing, from Natural Earth (public domain). Coordinates are longitude and latitude (EPSG:4326).

india-states.geojson   28 states and 8 union territories. Columns: name, kind
world.geojson          248 countries. Columns: name, iso3, continent

The borders of India are the ones the Government of India shows. Always use these files for a map with India in it.

import geopandas as gpd
import matplotlib.pyplot as plt
india = gpd.read_file("/maps/india-states.geojson")
ax = india.plot(figsize=(9, 10), color="#e8dfd0", edgecolor="#7a6a55", linewidth=0.6)
for name, point in zip(india.name, india.representative_point()):
    ax.annotate(name, (point.x, point.y), ha="center", fontsize=6)
ax.set_axis_off()
plt.savefig("india.png", dpi=200, bbox_inches="tight")

To colour by your own numbers: india = india.merge(table, on="name"), then india.plot(column="value", legend=True).
Only the outline of the country: india.dissolve().
