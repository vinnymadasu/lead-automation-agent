.PHONY: install test eval eval-llm demo serve dataset diagram

install:
	pip install -r requirements.txt

test:
	pytest -q

dataset:
	python eval/dataset/build_dataset.py

eval:
	python -m eval.run_eval

eval-llm:
	python -m eval.run_eval --with-llm groq

demo:
	python scripts/demo.py

serve:
	uvicorn leadflow.server:app --reload --port 8000

diagram:
	mmdc -i docs/workflow.mmd -o docs/workflow.png -w 1600 -b white -s 2
