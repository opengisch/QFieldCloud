from django_migrate_sql.config import SQLItem

sql_items = [
    SQLItem(
        "delta_delta_geom_trigger_func",
        r"""
            CREATE OR REPLACE FUNCTION delta_delta_geom_trigger_func()
            RETURNS trigger
            AS
            $$
                DECLARE
                    delta_srid int;
                    old_geom_wkt text;
                    new_geom_wkt text;
                BEGIN
                    SELECT CASE
                        WHEN jsonb_extract_path_text(NEW.content, 'localLayerCrs') ~ '^EPSG:\d{1,10}$'
                        THEN
                            REGEXP_REPLACE(jsonb_extract_path_text(NEW.content, 'localLayerCrs'), '\D*', '', 'g')::int
                        ELSE
                            NULL
                        END INTO delta_srid;

                    old_geom_wkt := NULLIF( TRIM( jsonb_extract_path_text(NEW.content, 'old', 'geometry') ), '');
                    new_geom_wkt := NULLIF( TRIM( jsonb_extract_path_text(NEW.content, 'new', 'geometry') ), '');

                    IF delta_srid IS NOT NULL
                        AND EXISTS(
                            SELECT *
                            FROM spatial_ref_sys
                            WHERE auth_name = 'EPSG'
                                AND auth_srid = delta_srid
                        )
                    THEN
                        BEGIN
                            NEW.old_geom := ST_Transform( ST_SetSRID( ST_Force2D( ST_GeomFromText( REPLACE( old_geom_wkt, 'nan', '0' ) ) ), delta_srid ), 4326 );
                        EXCEPTION WHEN OTHERS THEN
                            NEW.old_geom := NULL;
                        END;
                        BEGIN
                            NEW.new_geom := ST_Transform( ST_SetSRID( ST_Force2D( ST_GeomFromText( REPLACE( new_geom_wkt, 'nan', '0' ) ) ), delta_srid ), 4326 );
                        EXCEPTION WHEN OTHERS THEN
                            NEW.new_geom := NULL;
                        END;
                    ELSE
                        NEW.old_geom := NULL;
                        NEW.new_geom := NULL;
                    END IF;

                    IF ST_GeometryType(NEW.old_geom) IN ('ST_CircularString', 'ST_CompoundCurve', 'ST_CurvePolygon', 'ST_MultiCurve', 'ST_MultiSurface')
                    THEN
                        NEW.old_geom := ST_CurveToLine(NEW.old_geom);
                    END IF;

                    IF ST_GeometryType(NEW.new_geom) IN ('ST_CircularString', 'ST_CompoundCurve', 'ST_CurvePolygon', 'ST_MultiCurve', 'ST_MultiSurface')
                    THEN
                        NEW.new_geom := ST_CurveToLine(NEW.new_geom);
                    END IF;

                    RETURN NEW;
                END;
            $$
            LANGUAGE PLPGSQL
        """,
        r"""
            DROP FUNCTION IF EXISTS delta_delta_geom_trigger_func()
        """,
        replace=True,
    ),
    SQLItem(
        "delta_delta_geom_update_trigger",
        r"""
            CREATE TRIGGER delta_delta_geom_update_trigger BEFORE UPDATE ON delta_delta
            FOR EACH ROW
            WHEN (OLD.content IS DISTINCT FROM NEW.content)
            EXECUTE FUNCTION delta_delta_geom_trigger_func()
        """,
        r"""
            DROP TRIGGER IF EXISTS delta_delta_geom_update_trigger ON delta_delta
        """,
    ),
    SQLItem(
        "delta_delta_geom_insert_trigger",
        r"""
            CREATE TRIGGER delta_delta_geom_insert_trigger BEFORE INSERT ON delta_delta
            FOR EACH ROW
            EXECUTE FUNCTION delta_delta_geom_trigger_func()
        """,
        r"""
            DROP TRIGGER IF EXISTS delta_delta_geom_insert_trigger ON delta_delta
        """,
    ),
]
