-- PostgreSQL 16 + PostGIS. The loader owns this schema and atomically
-- replaces its data, preserving table identities and grants across refreshes.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS terrascope;

CREATE TABLE IF NOT EXISTS terrascope.snapshot_metadata (
    mineral_id text PRIMARY KEY,
    snapshot_sha256 text NOT NULL CHECK (snapshot_sha256 ~ '^[0-9a-f]{64}$'),
    artifacts jsonb NOT NULL,
    manifests jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Use duplicate short rings at the seam so that both +180 and -180
-- queries hit a crossing cell without drawing an edge across the world.
CREATE TABLE IF NOT EXISTS terrascope.grid_h3_r4 (
    h3_index text NOT NULL CHECK (h3_index ~ '^84[0-9a-f]{13}$'),
    lat double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    area_km2 double precision NOT NULL CHECK (area_km2 > 0),
    land_area_km2 double precision NOT NULL CHECK (land_area_km2 > 0 AND land_area_km2 <= area_km2),
    country_iso3 text,
    country_name text,
    continent text,
    holdout_region text,
    spatial_block_id text NOT NULL,
    geom geometry(Polygon, 4326) NOT NULL,
    geom_wrapped geometry(Polygon, 4326),
    PRIMARY KEY (h3_index)
);

-- Feature gaps stay SQL NULL. Coverage indicators are always present.
CREATE TABLE IF NOT EXISTS terrascope.features_h3_r4 (
    h3_index text NOT NULL,
    tect_dist_convergent_km real,
    tect_dist_divergent_km real,
    tect_dist_transform_km real,
    tect_dist_boundary_km real,
    tect_boundary_density_250km integer,
    tect_dist_orogen_km real,
    tect_in_orogen smallint CHECK (tect_in_orogen IN (0, 1)),
    tect_dist_volcano_km real,
    tect_plate_code text,
    bias_dist_coast_km real,
    bias_dist_city_km real,
    bias_abs_lat real,
    topo_elev_mean_m real,
    topo_elev_std_m real,
    topo_elev_min_m real,
    topo_elev_max_m real,
    topo_relief_m real,
    topo_slope_mean_deg real,
    topo_tri real,
    cov_topography real NOT NULL CHECK (cov_topography BETWEEN 0 AND 1),
    geophys_mag_mean_nt real,
    geophys_mag_std_nt real,
    geophys_mag_abs_max_nt real,
    geophys_mag_grad_mean real,
    cov_magnetic real NOT NULL CHECK (cov_magnetic BETWEEN 0 AND 1),
    geophys_grav_bouguer_mean_mgal real,
    geophys_grav_bouguer_std_mgal real,
    geophys_grav_grad_mean real,
    cov_gravity real NOT NULL CHECK (cov_gravity BETWEEN 0 AND 1),
    geophys_grav_freeair_mean_mgal real,
    cov_freeair real NOT NULL CHECK (cov_freeair BETWEEN 0 AND 1),
    geo_dominant_lith text,
    geo_dominant_rock_class text,
    geo_map_color_hex text,
    geo_unit_diversity smallint,
    bias_geology_unit_density integer,
    geo_frac_plutonic real CHECK (geo_frac_plutonic BETWEEN 0 AND 1),
    geo_frac_volcanic real CHECK (geo_frac_volcanic BETWEEN 0 AND 1),
    geo_frac_igneous real CHECK (geo_frac_igneous BETWEEN 0 AND 1),
    geo_frac_sedimentary real CHECK (geo_frac_sedimentary BETWEEN 0 AND 1),
    geo_frac_metamorphic real CHECK (geo_frac_metamorphic BETWEEN 0 AND 1),
    geo_frac_unconsolidated real CHECK (geo_frac_unconsolidated BETWEEN 0 AND 1),
    geo_neighbor_frac_igneous real,
    geo_age_min_ma real,
    geo_age_max_ma real,
    geo_age_mid_ma real,
    geo_age_log_ma real,
    bias_unconsolidated_cover real,
    cov_surface_map real NOT NULL CHECK (cov_surface_map BETWEEN 0 AND 1),
    cov_lithology real NOT NULL CHECK (cov_lithology BETWEEN 0 AND 1),
    cov_geology real NOT NULL CHECK (cov_geology BETWEEN 0 AND 1),
    cov_geologic_age real NOT NULL CHECK (cov_geologic_age BETWEEN 0 AND 1),
    PRIMARY KEY (h3_index),
    FOREIGN KEY (h3_index) REFERENCES terrascope.grid_h3_r4(h3_index)
);

-- Ordered by h3_index, these vectors are the exact FAISS row sequence.
CREATE TABLE IF NOT EXISTS terrascope.embeddings_h3_r4 (
    h3_index text NOT NULL,
    embedding real[] NOT NULL CHECK (array_ndims(embedding) = 1 AND cardinality(embedding) = 64),
    PRIMARY KEY (h3_index),
    FOREIGN KEY (h3_index) REFERENCES terrascope.grid_h3_r4(h3_index)
);

CREATE TABLE IF NOT EXISTS terrascope.deposits (
    deposit_id text NOT NULL,
    mineral_id text NOT NULL,
    name text NOT NULL,
    country text NOT NULL,
    region text NOT NULL,
    lat double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    h3_r4 text NOT NULL,
    deposit_type text,
    status text,
    tonnage_mt double precision,
    cu_grade_pct double precision,
    contained_cu_kt double precision,
    discovery_year integer,
    age_ma double precision,
    source text NOT NULL,
    geom geometry(Point, 4326) GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lon, lat), 4326)) STORED,
    PRIMARY KEY (mineral_id, deposit_id),
    FOREIGN KEY (mineral_id) REFERENCES terrascope.snapshot_metadata(mineral_id),
    FOREIGN KEY (h3_r4) REFERENCES terrascope.grid_h3_r4(h3_index)
);

CREATE TABLE IF NOT EXISTS terrascope.predictions (
    h3_index text NOT NULL,
    mineral_id text NOT NULL,
    site_count integer NOT NULL CHECK (site_count >= 0),
    deposit_count integer NOT NULL CHECK (deposit_count BETWEEN 0 AND site_count),
    y_site smallint NOT NULL CHECK (y_site IN (0, 1)),
    y_deposit smallint NOT NULL CHECK (y_deposit BETWEEN 0 AND y_site),
    spatial_fold smallint NOT NULL CHECK (spatial_fold BETWEEN 0 AND 4),
    exploration_propensity real NOT NULL CHECK (exploration_propensity BETWEEN 0 AND 1),
    prospectivity_score real NOT NULL CHECK (prospectivity_score BETWEEN 0 AND 1),
    mean_oob_margin real NOT NULL,
    score_logistic_baseline real NOT NULL,
    score_xgb_naive real NOT NULL,
    score_xgb_pu_unweighted real NOT NULL,
    prospectivity_percentile real NOT NULL CHECK (prospectivity_percentile BETWEEN 0 AND 100),
    prospectivity_tier text NOT NULL,
    uncertainty_ensemble_std real NOT NULL,
    uncertainty_data_gap real NOT NULL,
    uncertainty_score real NOT NULL CHECK (uncertainty_score BETWEEN 0 AND 1),
    uncertainty_tier text NOT NULL,
    PRIMARY KEY (mineral_id, h3_index),
    FOREIGN KEY (mineral_id) REFERENCES terrascope.snapshot_metadata(mineral_id),
    FOREIGN KEY (h3_index) REFERENCES terrascope.grid_h3_r4(h3_index)
);

CREATE TABLE IF NOT EXISTS terrascope.shap_values (
    h3_index text NOT NULL,
    mineral_id text NOT NULL,
    shap_base_value real NOT NULL,
    shap_domain_tectonics real NOT NULL,
    shap_domain_geology real NOT NULL,
    shap_domain_age real NOT NULL,
    shap_domain_topography real NOT NULL,
    shap_domain_magnetics real NOT NULL,
    shap_domain_gravity real NOT NULL,
    shap_tect_dist_boundary_km real NOT NULL,
    shap_tect_dist_convergent_km real NOT NULL,
    shap_tect_dist_divergent_km real NOT NULL,
    shap_tect_dist_transform_km real NOT NULL,
    shap_tect_dist_orogen_km real NOT NULL,
    shap_tect_in_orogen real NOT NULL,
    shap_tect_boundary_density_250km real NOT NULL,
    shap_tect_dist_volcano_km real NOT NULL,
    shap_geo_frac_plutonic real NOT NULL,
    shap_geo_frac_volcanic real NOT NULL,
    shap_geo_frac_igneous real NOT NULL,
    shap_geo_frac_sedimentary real NOT NULL,
    shap_geo_frac_metamorphic real NOT NULL,
    shap_geo_frac_unconsolidated real NOT NULL,
    shap_geo_neighbor_frac_igneous real NOT NULL,
    shap_geo_age_min_ma real NOT NULL,
    shap_geo_age_max_ma real NOT NULL,
    shap_geo_age_mid_ma real NOT NULL,
    shap_geo_age_log_ma real NOT NULL,
    shap_geo_unit_diversity real NOT NULL,
    shap_geo_dominant_lith real NOT NULL,
    shap_geo_dominant_rock_class real NOT NULL,
    shap_topo_elev_mean_m real NOT NULL,
    shap_topo_elev_std_m real NOT NULL,
    shap_topo_elev_min_m real NOT NULL,
    shap_topo_elev_max_m real NOT NULL,
    shap_topo_relief_m real NOT NULL,
    shap_topo_slope_mean_deg real NOT NULL,
    shap_topo_tri real NOT NULL,
    shap_geophys_mag_mean_nt real NOT NULL,
    shap_geophys_mag_std_nt real NOT NULL,
    shap_geophys_mag_abs_max_nt real NOT NULL,
    shap_geophys_mag_grad_mean real NOT NULL,
    shap_geophys_grav_bouguer_mean_mgal real NOT NULL,
    shap_geophys_grav_bouguer_std_mgal real NOT NULL,
    shap_geophys_grav_freeair_mean_mgal real NOT NULL,
    shap_geophys_grav_grad_mean real NOT NULL,
    PRIMARY KEY (mineral_id, h3_index),
    FOREIGN KEY (mineral_id, h3_index) REFERENCES terrascope.predictions(mineral_id, h3_index)
);

CREATE TABLE IF NOT EXISTS terrascope.blind_predictions (
    h3_index text NOT NULL,
    mineral_id text NOT NULL,
    holdout_region text NOT NULL,
    site_count integer NOT NULL CHECK (site_count >= 0),
    deposit_count integer NOT NULL CHECK (deposit_count BETWEEN 0 AND site_count),
    y_site smallint NOT NULL CHECK (y_site IN (0, 1)),
    y_deposit smallint NOT NULL CHECK (y_deposit BETWEEN 0 AND y_site),
    blind_score real NOT NULL CHECK (blind_score BETWEEN 0 AND 1),
    blind_area_percentile double precision NOT NULL CHECK (blind_area_percentile BETWEEN 0 AND 100),
    top_area_pct double precision NOT NULL CHECK (top_area_pct BETWEEN 0 AND 100),
    blind_rank integer NOT NULL CHECK (blind_rank > 0),
    blind_uncertainty_std real NOT NULL,
    exploration_propensity real NOT NULL CHECK (exploration_propensity BETWEEN 0 AND 1),
    in_top_1pct boolean NOT NULL,
    in_top_5pct boolean NOT NULL,
    in_top_10pct boolean NOT NULL,
    in_top_20pct boolean NOT NULL,
    score_logistic_baseline real NOT NULL,
    score_xgb_naive real NOT NULL,
    score_xgb_pu_unweighted real NOT NULL,
    PRIMARY KEY (mineral_id, h3_index),
    FOREIGN KEY (mineral_id, h3_index) REFERENCES terrascope.predictions(mineral_id, h3_index),
    UNIQUE (mineral_id, holdout_region, blind_rank)
);

CREATE TABLE IF NOT EXISTS terrascope.multimodal_predictions (
    h3_index text NOT NULL,
    mineral_id text NOT NULL,
    holdout_region text,
    spatial_fold smallint NOT NULL CHECK (spatial_fold BETWEEN 0 AND 4),
    multimodal_score real NOT NULL CHECK (multimodal_score BETWEEN 0 AND 1),
    blind_score real CHECK (blind_score BETWEEN 0 AND 1),
    PRIMARY KEY (mineral_id, h3_index),
    FOREIGN KEY (mineral_id, h3_index) REFERENCES terrascope.predictions(mineral_id, h3_index)
);

CREATE INDEX IF NOT EXISTS grid_geom_gist ON terrascope.grid_h3_r4 USING GIST (geom);
CREATE INDEX IF NOT EXISTS grid_wrapped_gist ON terrascope.grid_h3_r4 USING GIST (geom_wrapped);
CREATE INDEX IF NOT EXISTS deposits_geom_gist ON terrascope.deposits USING GIST (geom);
CREATE INDEX IF NOT EXISTS deposits_cell ON terrascope.deposits(mineral_id, h3_r4);
CREATE INDEX IF NOT EXISTS deposits_filters ON terrascope.deposits(mineral_id, region, status, discovery_year);
CREATE INDEX IF NOT EXISTS grid_region ON terrascope.grid_h3_r4(holdout_region);
