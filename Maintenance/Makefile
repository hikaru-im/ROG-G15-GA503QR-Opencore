PYTHON ?= /usr/bin/python3
TOOL := efi_guard.py

.PHONY: check snapshot verify-recovery verify-snapshot test

check:
	$(PYTHON) $(TOOL) check

snapshot:
	@test -n "$(LABEL)" || (echo 'Usage: make snapshot LABEL=short-change-name' >&2; exit 2)
	$(PYTHON) $(TOOL) snapshot --label "$(LABEL)"

verify-recovery:
	@test -n "$(PACKAGE)" || (echo 'Usage: make verify-recovery PACKAGE=/Volumes/ESP/package' >&2; exit 2)
	$(PYTHON) $(TOOL) verify-recovery "$(PACKAGE)"

verify-snapshot:
	@test -n "$(SNAPSHOT)" || (echo 'Usage: make verify-snapshot SNAPSHOT=../Backups/name' >&2; exit 2)
	$(PYTHON) $(TOOL) verify-snapshot "$(SNAPSHOT)"

test:
	$(PYTHON) -m unittest discover -s tests -p 'test_*.py' -v
