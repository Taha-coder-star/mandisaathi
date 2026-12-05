# One image, three roles (RFC D15). Pick the role with the command:
#   web:    default CMD
#   worker: python -m app.worker
#   batch:  python -m mandi.batch --day YYYY-MM-DD   (one run, exits)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv

# libgomp1: OpenMP runtime the LightGBM wheel links against (F1 scoring in the batch, task 12.1, D-056)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY app ./app
COPY mandi ./mandi
COPY data/synthetic/spec.yaml ./data/synthetic/spec.yaml
COPY data/distance_cache.csv ./data/distance_cache.csv
# onion Q&A agent (D-088): python -m mandi.kb.load reads these (demo_reset step 8); the _pk pair loads with CROP_QA=1 (D-093)
COPY data/crop_kb/sources.yaml data/crop_kb/onion.yaml data/crop_kb/sources_pk.yaml data/crop_kb/onion_pk.yaml ./data/crop_kb/
# keyword search + crop routing (D-093): mandi/parse.py reads the glossary at import; search reads the safety lexicon
COPY data/crop_kb/glossary.yaml data/crop_kb/safety_lexicon.yaml ./data/crop_kb/
# batch (12.1): the frozen F1 model, ps_v1 and the synthetic daily feed
COPY models ./models
COPY params/ps_v1.yaml ./params/ps_v1.yaml
COPY scripts/make_synthetic.py ./scripts/make_synthetic.py
COPY scripts/check_demo_coverage.py ./scripts/check_demo_coverage.py
# scenario 4 trigger (16.1, D-072): sh scripts/demo_trigger_alert.sh runs it in the batch container
COPY scripts/demo_trigger_alert.py ./scripts/demo_trigger_alert.py
RUN pip install ".[ml]" && useradd --system --no-create-home mandi

USER mandi
EXPOSE 8000
CMD ["uvicorn", "app.web:app", "--host", "0.0.0.0", "--port", "8000"]
