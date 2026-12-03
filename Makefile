PY ?= python3

.PHONY: help setup fonts data news content site sample serve test all

help:
	@echo "make setup    install Python packages"
	@echo "make fonts    download the site fonts and county shapes (once)"
	@echo "make sample   build the site from synthetic data, for layout work"
	@echo "make data     pull CDC data and news, rebuild content"
	@echo "make site     build site/ from real data"
	@echo "make serve    preview site/ at http://127.0.0.1:8000"
	@echo "make test     run the tests"

setup:
	$(PY) -m pip install -r requirements.txt -r requirements-dev.txt

fonts:
	$(PY) scripts/get_fonts.py
	$(PY) scripts/get_geo.py

data:
	$(PY) -m pipeline baseline
	$(PY) -m pipeline resp
	$(PY) -m pipeline flu
	$(PY) -m pipeline news
	$(PY) -m pipeline content

news:
	$(PY) -m pipeline news

content:
	$(PY) -m pipeline content

site:
	$(PY) -m pipeline site

sample:
	$(PY) -m pipeline sample

serve:
	$(PY) scripts/serve.py

test:
	$(PY) -m pytest -q

all: data site
