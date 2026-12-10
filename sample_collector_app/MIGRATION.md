# Migration provenance

Source: SEScripts commit `1de6826d687ef8deb9f59f32984b1b4a8db8e86b`. Only the runtime dependency closure,
Sample Collector frontend, default config, installer assets and app tests were
copied. Unrelated CLI/connector work and uncommitted helpers were excluded.

The original SEScripts files remain available because several support modules
are also used by its CLI. This directory is now the self-contained copy for
further Sample Collector work; it has no imports or absolute paths into SEScripts.

Runtime source files before namespace adaptation:

- `database/__init__.py`
- `database/scan_results_base_db.py`
- `database/search_results_tinydb.py`
- `desktop/se_tools_desktop.py`
- `dpa_client/__init__.py`
- `dpa_client/dpa_models.py`
- `models/__init__.py`
- `models/config.py`
- `models/file_info.py`
- `repository/__init__.py`
- `repository/const.py`
- `repository/dcloud/__init__.py`
- `repository/dcloud/dcloud_search.py`
- `repository/downloader.py`
- `repository/exceptions.py`
- `repository/factory.py`
- `repository/malwarebazaar/__init__.py`
- `repository/malwarebazaar/mb_downloader.py`
- `repository/malwarebazaar/mb_search.py`
- `repository/models/__init__.py`
- `repository/models/file_info_model_field_names.py`
- `repository/models/search.py`
- `repository/models/vendors.py`
- `repository/models/verdicts.py`
- `repository/search.py`
- `repository/utils.py`
- `repository/view.py`
- `repository/vt3/__init__.py`
- `repository/vt3/vt3_downloader.py`
- `repository/vt3/vt3_search.py`
- `repository/workers/__init__.py`
- `repository/workers/repository_download_worker.py`
- `repository/workers/repository_search_worker.py`
- `utils/__init__.py`
- `utils/async_ops.py`
- `utils/date_ops.py`
- `utils/file_ops.py`
- `utils/logging.py`
- `webapps/__init__.py`
- `webapps/dependencies.py`
- `webapps/dianna.py`
- `webapps/dsxa_scan.py`
- `webapps/hash_lookup.py`
- `webapps/local_samples.py`
- `webapps/sample_pipeline.py`
- `webapps/sample_sets.py`
- `webapps/se_tools_app.py`
- `webapps/version.py`
- `workers/__init__.py`
- `workers/config_worker.py`
- `workers/models/__init__.py`
- `workers/models/scan_results.py`
