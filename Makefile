# All targets run from the repository root. Bedrock targets need AWS credentials:
#   export AWS_PROFILE=<profile> AWS_REGION=us-west-2
.PHONY: install test lint data escapes bench-pilot bench analyze serve diagram

install:         ## bytecode is precompiled: the sandbox cannot write __pycache__, and imports would recompile every run
	uv sync --compile-bytecode

test:
	uv run pytest -q

lint:
	uv run ruff check .

data:            ## InfiAgent-DABench validation split at a pinned commit, SHA-256 checked
	uv run python -m bench.download_data

escapes:         ## 33 escape attempts, each run in the sandbox and without it -> bench/results/sandbox_escapes.json
	uv run python -m bench.sandbox_escapes

bench-pilot:     ## 5 questions x 2 agents x 2 models, both judges; writes bench/results/pilot.json with the projection
	uv run python -m bench.run_bench --plan pilot --models us.anthropic.claude-haiku-5-5,qwen.qwen3-32b-v1:0
	uv run python -m bench.pilot_report

bench:           ## the measured run (resumable; stops before --budget), then the judges, then analysis
	uv run python -m bench.run_bench --plan main --models us.anthropic.claude-haiku-5-5,qwen.qwen3-32b-v1:0 --k 3 --stage agents --budget 9.5
	uv run python -m bench.run_bench --plan main --models us.anthropic.claude-haiku-5-5,qwen.qwen3-32b-v1:0 --k 3 --stage judges --budget 9.5
	$(MAKE) analyze

analyze:         ## runs -> results.json, traces, README tables, UI data
	uv run python -m bench.analyze
	uv run python -m bench.render_readme
	uv run python -m bench.export_ui

diagram:
	uv run python doc/make_architecture.py
	node ../scripts/excalidraw-render/render.mjs doc/architecture.excalidraw doc/architecture.svg

serve:
	uv run uvicorn dataexec.api:app_factory --factory --port 8000
