"""Build TerraScope's porphyry copper snapshot from two pinned USGS publications."""

import csv
import hashlib
import json
import re
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import h3
import pyarrow as pa
import pyarrow.parquet as pq

DATA = Path(__file__).resolve().parents[1] / "data"
MINERAL = "copper"
ITEM = "67210ae5d34ed0f827eaa791"
PRIMARY = (
    f"https://www.sciencebase.gov/catalog/file/get/{ITEM}"
    "?f=__disk__ba%2F0d%2Ff6%2Fba0df6a55b5f10d82c6df6de07dba4f15afa4835"
)
HISTORY = "https://pubs.usgs.gov/of/2008/1155/data/PorCuTX2008.txt"
SCHEMA = pa.schema(
    [
        pa.field("deposit_id", pa.string(), nullable=False),
        pa.field("mineral_id", pa.string(), nullable=False),
        pa.field("name", pa.string(), nullable=False),
        pa.field("country", pa.string(), nullable=False),
        pa.field("region", pa.string(), nullable=False),
        pa.field("lat", pa.float64(), nullable=False),
        pa.field("lon", pa.float64(), nullable=False),
        pa.field("h3_r4", pa.string(), nullable=False),
        ("deposit_type", pa.string()),
        ("status", pa.string()),
        ("tonnage_mt", pa.float64()),
        ("cu_grade_pct", pa.float64()),
        ("contained_cu_kt", pa.float64()),
        ("discovery_year", pa.int32()),
        ("age_ma", pa.float64()),
        pa.field("source", pa.string(), nullable=False),
    ]
)


def download(url: str, path: Path, sha256: str) -> dict:
    """Fail closed on changed source bytes, including HTML maintenance pages."""
    request = Request(
        url, headers={"User-Agent": "TerraScope/0.1 (USGS porphyry copper data ingestion)"}
    )
    print(f"Fetching {path.name}…", flush=True)
    for attempt in range(4):
        try:
            with urlopen(request, timeout=20) as response:
                data = response.read()
            break
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise ValueError(
            f"{path.name} SHA-256 {digest} changed, review USGS release before updating pin"
        )
    path.write_bytes(data)
    return {
        "source_url": url,
        "filename": path.name,
        "downloaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": digest,
    }


# Geographic approximations for Phase 1 navigation. Use versioned geologic
# masks, including buffers and shared-cell checks, before evaluating models.
REGIONS = {
    "Andes - Chile": {"Chile"},
    "Andes - Peru": {"Peru"},
    "Other Andes": {"Argentina", "Colombia", "Ecuador"},
    "Eastern South America": {"Brazil"},
    "SW Pacific & Indonesia": {
        "Indonesia",
        "Papua New Guinea",
        "Solomon Islands",
        "Fiji",
        "Vanuatu",
        "New Zealand",
    },
    "Australia": {"Australia"},
    "Tethyan Belt": {
        "Iran",
        "Turkey",
        "Armenia",
        "Azerbaijan",
        "Georgia",
        "Pakistan",
        "Afghanistan",
        "Romania",
        "Greece",
        "Bulgaria",
        "Serbia",
        "North Macedonia",
        "Bosnia and Herzegovina",
        "Hungary",
        "Slovakia",
        "Italy",
    },
    "Central Asia": {"Mongolia", "Kazakhstan", "Kyrgyzstan", "Uzbekistan"},
    "East Asia": {"China", "Taiwan (China)", "Republic of Korea"},
    "South & Southeast Asia": {
        "Malaysia",
        "Laos",
        "Thailand",
        "Cambodia",
        "Viet Nam",
        "Myanmar",
        "India",
        "Philippines",
    },
    "Northern & Western Europe": {"Finland", "United Kingdom", "Sweden", "Poland", "Belgium", "France"},
    "Africa": {"Morocco", "Burkina Faso", "Namibia", "Sudan", "Zambia"},
    "Central America & Caribbean": {
        "Cuba",
        "Panama",
        "Haiti",
        "Honduras",
        "Dominican Republic",
        "Costa Rica",
        "Nicaragua",
        "Jamaica",
    },
    "Northern North America": {"Canada"},
    "Mexico": {"Mexico"},
    "Russia": {"Russia"},
}
REGION_BY_COUNTRY = {country: region for region, countries in REGIONS.items() for country in countries}


def region_for(country: str, lat: float, lon: float) -> str:
    if country == "United States":
        if lat < 25 and lon > -80:
            return "Central America & Caribbean"
        if 31 <= lat <= 42 and -125 <= lon <= -102:
            return "SW North America"
        return "Northern North America" if lat >= 50 else "Other USA"
    if country == "China" and lat <= 34 and lon < 100:
        return "Tethyan Belt"
    return REGION_BY_COUNTRY[country]


def scalar(value: str) -> float | None:
    """Censored values and ranges cannot be represented as point estimates."""
    return float(value) if re.fullmatch(r"\d+(?:\.\d+)?", value.strip()) else None


def clean(rows: list[dict]) -> list[dict]:
    sites = {}
    for row in rows:
        name = " ".join(row["DEPOSIT"].split())
        country = row["COUNTRY"].strip()
        if country == "Canada-United States" and row["COUNTRY_ABR"] == "CAN":
            country = "Canada"
        lat, lon = float(row["LATITUDE"]), float(row["LONGITUDE"])
        if not (name and country and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"Invalid site {name!r} in {country!r} at {lat}, {lon}")

        # Preserve distinct sites at shared coordinates. The pinned release has
        # two Allard entries. Prefer the newer compilation (Dicken, 2016).
        key = (MINERAL, country, name, lat, lon)
        if key in sites and row["ORIGINAL_DATABASE_SOURCE"] != "Dicken and others (2016)":
            raise ValueError(f"Review new duplicate {key}")
        identifier = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]

        ore, copper = row["ORE_TONNAGE_MT"].strip(), row["CU_PERCENT"].strip()
        tonnage, grade = scalar(ore), scalar(copper)
        status = None
        if ore and copper:
            status = "deposit"
        elif not (ore or copper):
            status = "prospect"

        sites[key] = {
            "deposit_id": f"usgs-{MINERAL}-{identifier}",
            "mineral_id": MINERAL,
            "name": name,
            "country": country,
            "region": region_for(country, lat, lon),
            "lat": lat,
            "lon": lon,
            "h3_r4": h3.latlng_to_cell(lat, lon, 4),
            "deposit_type": row["CMMI_DEPOSIT_TYPE"].strip() or None,
            "status": status,
            "tonnage_mt": tonnage,
            "cu_grade_pct": grade,
            "contained_cu_kt": tonnage * grade * 10 if None not in (tonnage, grade) else None,
            "discovery_year": None,
            "age_ma": scalar(row["ASSIGNED_AGE_MA"]),
            "source": "USGS Magnin et al. (2025)",
        }
    return list(sites.values())


def normalized(name: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if c.isalnum())


def attach_years(sites: list[dict], history: list[dict]) -> None:
    """Use only unambiguous one-to-one discovery matches. Never use StartupDate."""
    by_name = defaultdict(list)
    for site in sites:
        by_name[site["country"], normalized(site["name"])].append(site)
    candidates = defaultdict(list)
    aliases = {
        "Macedonia": "North Macedonia",
        "Taiwan": "Taiwan (China)",
        "Puerto Rico": "United States",
    }
    for row in history:
        country = row["Country"].strip()
        key = (aliases.get(country, country), normalized(row["NameDeposit"]))
        position = (float(row["LatitudeDecimal"]), float(row["LongitudeDecimal"]))
        matches = [
            site
            for site in by_name.get(key, [])
            if h3.great_circle_distance(position, (site["lat"], site["lon"]), unit="km") <= 5
        ]
        if len(matches) == 1:
            candidates[matches[0]["deposit_id"]].append(row["DiscoveryDate"].strip())
    for site in sites:
        dates = candidates.get(site["deposit_id"], [])
        if len(dates) == 1 and re.fullmatch(r"\d{4}", dates[0]):
            site["discovery_year"] = int(dates[0])
            site["source"] += " + Singer et al. (2008)"


def ingest() -> Path:
    for folder in ("raw", "processed", "provenance"):
        (DATA / folder).mkdir(parents=True, exist_ok=True)
    output = DATA / "processed" / f"deposits_{MINERAL}.parquet"
    manifest = DATA / "provenance" / f"usgs_{MINERAL}.json"
    with TemporaryDirectory(dir=DATA / "raw") as folder:
        primary = Path(folder) / "Porphyry_datasheet.csv"
        supplement = Path(folder) / "PorCuTX2008.txt"
        metadata = download(
            PRIMARY, primary, "eedf7eb3f23fb29db617b4af97482df0574c0adfc5160276dae57aae76aaa550"
        )
        historical = download(
            HISTORY, supplement, "4c3b05ed53da331dd8ee52b3584cc25d43d674a37c9077bb2197e89a3c957a1c"
        )
        with primary.open(encoding="cp1252", newline="") as f:
            rows = list(csv.DictReader(f))
        with supplement.open(encoding="mac_roman", newline="") as f:
            history = list(csv.DictReader(f, delimiter="\t"))
        sites = clean(rows)
        attach_years(sites, history)
        years = [s["discovery_year"] for s in sites if s["discovery_year"] is not None]
        if not years or len({s["deposit_id"] for s in sites}) != len(sites):
            raise ValueError("Discovery match failure or duplicate deposit IDs")

        table = pa.Table.from_pylist(sites, schema=SCHEMA)
        staged = Path(folder) / output.name
        pq.write_table(table, staged, compression="zstd")
        if not pq.read_table(staged).equals(table):
            raise ValueError("Parquet verification failed")
        countries = Counter(s["country"] for s in sites)
        paired = len(sites) - table["contained_cu_kt"].null_count
        metadata.update(
            {
                "mineral_id": MINERAL,
                "doi": "https://doi.org/10.5066/P14CCESQ",
                "catalog_url": f"https://www.sciencebase.gov/catalog/item/{ITEM}?format=json",
                "raw_row_count": len(rows),
                "cleaned_row_count": len(sites),
                "parquet_sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
                "discovery_year_count": len(years),
                "discovery_year_pct": round(100 * len(years) / len(sites), 2),
                "discovery_year_range": [min(years), max(years)],
                "grade_tonnage_count": paired,
                "grade_tonnage_pct": round(100 * paired / len(sites), 2),
                "country_breakdown": dict(countries.most_common()),
                "status_counts": dict(Counter(s["status"] or "unknown" for s in sites)),
                "region_counts": dict(Counter(s["region"] for s in sites).most_common()),
                "discovery_source": {
                    **historical,
                    "doi": "https://doi.org/10.3133/ofr20081155",
                    "raw_row_count": len(history),
                    "method": "No discovery field in the 2025 release. Singer DiscoveryDate only, exact four digits, "
                    "unique country + normalized deposit name within 5 km. Other dates remain null.",
                },
                "cleaning": {
                    "duplicates": "Allard repeated at same coordinates. Kept Dicken (2016) entry over Singer (2008).",
                    "border": "Lexington-Lone Star (Canada-United States) counted once under USGS country code CAN.",
                    "status": "Derived using USGS SIR 2010-5090-Z Table 3 SiteStatus convention. Both grade and "
                    "tonnage reported = deposit, neither = prospect, partial reports = null. No mine status inferred.",
                    "status_reference": "https://pubs.usgs.gov/sir/2010/5090/z/sir20105090z.pdf",
                    "quantities": "Only scalar grade, tonnage and ASSIGNED_AGE_MA. Contained Cu (kt) = Mt × Cu (%) × 10.",
                    "region": "Geographic navigation groups derived from country and location, not geological boundaries.",
                },
            }
        )
        staged_manifest = Path(folder) / manifest.name
        staged_manifest.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for raw in (primary, supplement):
            raw.replace(DATA / "raw" / raw.name)
        staged.replace(output)
        staged_manifest.replace(manifest)
    return manifest


if __name__ == "__main__":
    report = json.loads(ingest().read_text(encoding="utf-8"))
    print(f"{report['raw_row_count']} USGS rows → {report['cleaned_row_count']} sites")
    print(
        f"Discovery years {report['discovery_year_range']}: {report['discovery_year_count']} "
        f"({report['discovery_year_pct']}%)"
    )
    print(f"Numeric grade and tonnage: {report['grade_tonnage_count']} ({report['grade_tonnage_pct']}%)")
    print("Top 10 countries:")
    for country, count in Counter(report["country_breakdown"]).most_common(10):
        print(f"  {country}: {count}")
