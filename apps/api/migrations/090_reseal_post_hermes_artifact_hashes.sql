-- Migration 090: Re-seal artifact_hash on 3 post-Hermes READY_FOR_REVIEW reports
-- whose initial hash drifted across PostgreSQL jsonb round-trip (negative zero / float
-- normalization in performance_drilldown) before compute_artifact_hash() unified
-- deterministic numeric canonicalization.
--
-- Strictly idempotent: each UPDATE only fires when document->>'artifact_hash' still
-- matches the exact pre-fix hash. Zero content, metric, status, or history mutation.

BEGIN;

UPDATE core_canonical_report_records
   SET document   = jsonb_set(document, '{artifact_hash}', '"0fb646a04a081489f034fde49cfb6a059fa51c3476e4d5cefcc149c914656fc5"'::jsonb),
       revision   = revision + 1,
       updated_at = now()
 WHERE entity_key = 'report:65a4fb07-84a5-5771-9d54-99b410ce5b1c:v2'
   AND document->>'artifact_hash' = 'fb0f5cccaa2a6a7964305edac8d8e2aa384fd3c8500d7fd8b8d2dbb0feec6c53';

UPDATE core_canonical_report_records
   SET document   = jsonb_set(document, '{artifact_hash}', '"d10c9acf2181de113eed1b8e0c0dca8bd8e3ace8f33a3c3d7042bc1f9cb5df3a"'::jsonb),
       revision   = revision + 1,
       updated_at = now()
 WHERE entity_key = 'report:f88d139d-bd30-5005-89e8-d58c30cce27a:v2'
   AND document->>'artifact_hash' = '413a0f421649ed00a0d094e865e5a7b08abb3ae6c6dc15c827676e34f5eed42a';

UPDATE core_canonical_report_records
   SET document   = jsonb_set(document, '{artifact_hash}', '"2aa8c54ec2f67725412b50fb68380cb305a06fdb77dd07e1f9c3738cc202c377"'::jsonb),
       revision   = revision + 1,
       updated_at = now()
 WHERE entity_key = 'report:378e4dc6-a3f1-55b9-9767-d740ec70e8a7:v7'
   AND document->>'artifact_hash' = '2df995865a4b8013c16621164645b04ed19586e027232960435f36e74e25f0a4';

COMMIT;
