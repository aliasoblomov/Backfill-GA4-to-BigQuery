# Contributing

Open an issue or pull request with the Python version, report grain, CLI or notebook entry point, and the expected and actual output. Use synthetic data and placeholder property, project and dataset values. Remove OAuth tokens, credential files and report outputs before sharing.

Run `python -m pip install -r requirements.txt 'nbformat>=5,<6'` and `python -m unittest discover -s tests -v`. Keep the CLI flags and exported columns compatible. Add a regression case for pagination, authentication, or warehouse write changes. Include source and license information for adapted material.

Test live writes only against a disposable dataset and an authorized GA4 property. Compare counts across two identical runs and verify data outside the requested dates stays intact.
