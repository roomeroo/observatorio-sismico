-- Gráfica configurable del panel: historial de versiones.
-- La versión publicada es la de published_at más reciente.
CREATE TABLE IF NOT EXISTS observatorio.chart_versions (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    prompt TEXT NOT NULL CHECK (char_length(prompt) <= 500),
    spec JSONB NOT NULL,
    model TEXT,
    latency_ms INTEGER,
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS chart_versions_published_idx
    ON observatorio.chart_versions (published_at DESC NULLS LAST);

-- Rol de la API pública: lee todo, y solo puede escribir en el historial de la gráfica.
-- Se crea sin login; el despliegue le asigna contraseña (ALTER ROLE ... LOGIN PASSWORD).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'observatorio_panel') THEN
        CREATE ROLE observatorio_panel NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA observatorio TO observatorio_panel;
GRANT SELECT ON ALL TABLES IN SCHEMA observatorio TO observatorio_panel;
ALTER DEFAULT PRIVILEGES IN SCHEMA observatorio GRANT SELECT ON TABLES TO observatorio_panel;
GRANT INSERT, UPDATE (published_at) ON observatorio.chart_versions TO observatorio_panel;
GRANT USAGE ON SEQUENCE observatorio.chart_versions_id_seq TO observatorio_panel;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'replay') THEN
        EXECUTE 'GRANT USAGE ON SCHEMA replay TO observatorio_panel';
        EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA replay TO observatorio_panel';
    END IF;
END
$$;
