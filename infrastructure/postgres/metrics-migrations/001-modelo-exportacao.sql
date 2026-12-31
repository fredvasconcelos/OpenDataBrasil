-- Executar no banco odb_metrics (superusuário ou odb_owner) antes de atualizar o agregador
-- (ADR-0027). O SET LOCAL ROLE faz as alterações como odb_owner, dono da tabela.
BEGIN;
SET LOCAL ROLE odb_owner;

ALTER TABLE public.access_daily ADD COLUMN IF NOT EXISTS modelo text NOT NULL DEFAULT '';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_constraint
        WHERE conrelid = 'public.access_daily'::regclass AND conname = 'access_daily_modelo'
    ) THEN
        ALTER TABLE public.access_daily ADD CONSTRAINT access_daily_modelo
            CHECK (modelo IN ('', 'plano', 'estrela'));
    END IF;

    IF NOT EXISTS (
        SELECT FROM pg_constraint
        WHERE conrelid = 'public.access_daily'::regclass AND conname = 'access_daily_download_modelo'
    ) THEN
        ALTER TABLE public.access_daily ADD CONSTRAINT access_daily_download_modelo
            CHECK (event = 'download' OR modelo = '');
    END IF;

    -- O agregador usa o nome da chave no ON CONFLICT. Evite reconstruir o índice
    -- se o modelo já ocupa a oitava posição, logo após o formato.
    IF NOT EXISTS (
        SELECT FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[8]
        WHERE c.conrelid = 'public.access_daily'::regclass AND c.contype = 'p'
          AND c.conname = 'access_daily_pk' AND a.attname = 'modelo'
    ) THEN
        ALTER TABLE public.access_daily DROP CONSTRAINT IF EXISTS access_daily_pk;
        ALTER TABLE public.access_daily ADD CONSTRAINT access_daily_pk
            PRIMARY KEY (day, event, country, uf, route, kpi_id, format, modelo, referrer_domain);
    END IF;
END
$$;

COMMENT ON COLUMN public.access_daily.modelo IS
    $$Modelo da exportação. '' = não registrado, inclusive nos downloads anteriores a 31/12/2026.$$;
COMMIT;
