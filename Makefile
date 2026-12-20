PYTHON ?= python
DATASET ?= evals/golden.jsonl

.PHONY: help dev install seed run test lint format eval docker down clean

help:
	@echo "make dev      - 安装依赖（含 dev，等价于 install）"
	@echo "make install  - 安装依赖（含 dev）"
	@echo "make seed     - 生成演示库并预置 3 条历史"
	@echo "make run      - 启动开发服务器（http://127.0.0.1:8000）"
	@echo "make test     - 运行 pytest"
	@echo "make lint     - ruff check"
	@echo "make eval     - 运行离线评测（mock）"
	@echo "make docker   - docker compose up --build"

dev: install

install:
	$(PYTHON) -m pip install -e ".[dev]"

seed:
	$(PYTHON) scripts/seed_demo.py --with-runs

run:
	$(PYTHON) -m uvicorn app.main:app --reload

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check .

format:
	$(PYTHON) -m ruff format .

eval:
	$(PYTHON) -m app.eval --dataset $(DATASET) --provider mock --min-exec-accuracy 0.7

docker:
	docker compose up --build

down:
	docker compose down

clean:
	$(PYTHON) -c "import pathlib, shutil; [pathlib.Path(p).unlink(missing_ok=True) for p in ('data/demo.db', 'data/meta.db')]; [shutil.rmtree(p, ignore_errors=True) for p in ('reports', '.pytest_cache', '.ruff_cache')]"