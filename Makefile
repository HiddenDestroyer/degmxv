# free signals: https://194-242-56-10.sslip.io/m/gh
# Common tasks. Run `make help`.
PY := .venv/bin/python
export PYTHONPATH := backend

.PHONY: help install run demo test test-unit test-integration test-e2e test-failure health backup service-install service-status logs
help:
	@grep -E '^[a-z-]+:' Makefile | cut -d: -f1
install:        ; ./scripts/install.sh
run:            ; ./scripts/start.sh
demo:           ; APP_MODE=demo ./scripts/start.sh
test:           ; $(PY) -m pytest
test-unit:      ; $(PY) -m pytest tests/unit
test-integration: ; $(PY) -m pytest tests/integration
test-e2e:       ; $(PY) -m pytest tests/end_to_end
test-failure:   ; $(PY) -m pytest tests/failure
health:         ; ./scripts/healthcheck.sh
backup:         ; ./scripts/backup.sh
service-install: ; ./scripts/install_service.sh
service-status: ; systemctl --user status indian-stock-ai-agent --no-pager
logs:           ; journalctl --user -u indian-stock-ai-agent -n 100 --no-pager
