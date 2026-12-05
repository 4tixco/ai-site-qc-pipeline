CONFIG ?= config/qc.sample.json
NOW ?= 2026-12-05T06:00:00-07:00

.PHONY: sample check test demo
sample:
	python3 scripts/make_sample_site.py
check: sample
	python3 -m qcpipe --now $(NOW) check --config $(CONFIG)
test:
	python3 -m unittest discover -s tests -v
demo: sample
	cp examples/queue/sample-queue.json /tmp/qc-demo-queue.json
	python3 -m qcpipe --now $(NOW) preflight --queue /tmp/qc-demo-queue.json --owner dated-content --status examples/status/sample-status.json || true
	python3 -m qcpipe --now $(NOW) escalate --queue /tmp/qc-demo-queue.json || true
	python3 -m qcpipe --now $(NOW) plan --queue /tmp/qc-demo-queue.json
	python3 -m qcpipe --now $(NOW) verify --config $(CONFIG) --queue /tmp/qc-demo-queue.json
