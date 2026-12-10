.PHONY: install test demo bench
install:
	python3 -m pip install -r requirements-dev.txt
test:
	python3 -m pytest -q
demo:
	./scripts/demo_blind_export.sh demo_out
bench:   # blind benchmarks on any factory-style directory: make bench DIR=path/to/out_holdout_standard
	python3 -m benchmarks.factory_gl $(DIR)
	python3 -m benchmarks.factory_tables $(DIR)
	python3 -m benchmarks.factory_statements $(DIR)
	python3 -m benchmarks.factory_ties $(DIR)
