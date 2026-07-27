PYTHON ?= python3

.PHONY: repository-policy test-governance governance

repository-policy:
	$(PYTHON) scripts/check_repository_policy.py --root .

test-governance:
	$(PYTHON) -m pytest -q tests/unit/test_repository_policy.py

governance: repository-policy test-governance
