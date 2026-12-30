import django_migrate_sql.operations
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0122_move_delta_models"),
        ("delta", "0001_initial"),
    ]

    operations = [
        # The field has an explicit `through` model, so there are no changes in the database.
        migrations.AddField(
            model_name="delta",
            name="jobs_to_apply",
            field=models.ManyToManyField(
                through="core.ApplyJobDelta",
                to="core.applyjob",
            ),
        ),
        django_migrate_sql.operations.CreateSQL(
            name="delta_delta_geom_trigger_func",
            sql="\nCREATE OR REPLACE FUNCTION delta_delta_geom_trigger_func()\nRETURNS trigger\nAS\n$$\n    DECLARE\n        delta_srid int;\n        old_geom_wkt text;\n        new_geom_wkt text;\n    BEGIN\n        SELECT CASE\n            WHEN jsonb_extract_path_text(NEW.content, 'localLayerCrs') ~ '^EPSG:\\d{1,10}$'\n            THEN\n                REGEXP_REPLACE(jsonb_extract_path_text(NEW.content, 'localLayerCrs'), '\\D*', '', 'g')::int\n            ELSE\n                NULL\n            END INTO delta_srid;\n\n        old_geom_wkt := NULLIF( TRIM( jsonb_extract_path_text(NEW.content, 'old', 'geometry') ), '');\n        new_geom_wkt := NULLIF( TRIM( jsonb_extract_path_text(NEW.content, 'new', 'geometry') ), '');\n\n        IF delta_srid IS NOT NULL\n            AND EXISTS(\n                SELECT *\n                FROM spatial_ref_sys\n                WHERE auth_name = 'EPSG'\n                    AND auth_srid = delta_srid\n            )\n        THEN\n            BEGIN\n                NEW.old_geom := ST_Transform( ST_SetSRID( ST_Force2D( ST_GeomFromText( REPLACE( old_geom_wkt, 'nan', '0' ) ) ), delta_srid ), 4326 );\n            EXCEPTION WHEN OTHERS THEN\n                NEW.old_geom := NULL;\n            END;\n            BEGIN\n                NEW.new_geom := ST_Transform( ST_SetSRID( ST_Force2D( ST_GeomFromText( REPLACE( new_geom_wkt, 'nan', '0' ) ) ), delta_srid ), 4326 );\n            EXCEPTION WHEN OTHERS THEN\n                NEW.new_geom := NULL;\n            END;\n        ELSE\n            NEW.old_geom := NULL;\n            NEW.new_geom := NULL;\n        END IF;\n\n        IF ST_GeometryType(NEW.old_geom) IN ('ST_CircularString', 'ST_CompoundCurve', 'ST_CurvePolygon', 'ST_MultiCurve', 'ST_MultiSurface')\n        THEN\n            NEW.old_geom := ST_CurveToLine(NEW.old_geom);\n        END IF;\n\n        IF ST_GeometryType(NEW.new_geom) IN ('ST_CircularString', 'ST_CompoundCurve', 'ST_CurvePolygon', 'ST_MultiCurve', 'ST_MultiSurface')\n        THEN\n            NEW.new_geom := ST_CurveToLine(NEW.new_geom);\n        END IF;\n\n        RETURN NEW;\n    END;\n$$\nLANGUAGE PLPGSQL\n",
            reverse_sql="\nDROP FUNCTION IF EXISTS delta_delta_geom_trigger_func()\n",
        ),
        django_migrate_sql.operations.CreateSQL(
            name="delta_delta_geom_update_trigger",
            sql="\nCREATE TRIGGER delta_delta_geom_update_trigger BEFORE UPDATE ON delta_delta\nFOR EACH ROW\nWHEN (OLD.content IS DISTINCT FROM NEW.content)\nEXECUTE FUNCTION delta_delta_geom_trigger_func()\n",
            reverse_sql="\nDROP TRIGGER IF EXISTS delta_delta_geom_update_trigger ON delta_delta\n",
        ),
        django_migrate_sql.operations.CreateSQL(
            name="delta_delta_geom_insert_trigger",
            sql="\nCREATE TRIGGER delta_delta_geom_insert_trigger BEFORE INSERT ON delta_delta\nFOR EACH ROW\nEXECUTE FUNCTION delta_delta_geom_trigger_func()\n",
            reverse_sql="\nDROP TRIGGER IF EXISTS delta_delta_geom_insert_trigger ON delta_delta\n",
        ),
    ]
