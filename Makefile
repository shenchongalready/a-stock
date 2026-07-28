.PHONY: policy policy-test policy-check ci-artifacts-test

POLICY_ARGS ?=

policy:
	@node_version="$$(node -p 'process.versions.node')"; test "$$node_version" = "22.17.0" || { echo "repository policy: Node version drift: $$node_version"; exit 1; }
	@npm_version="$$(npm --version)"; test "$$npm_version" = "11.16.0" || { echo "repository policy: npm version drift: $$npm_version"; exit 1; }
	node --test scripts/check_repository_policy.test.mjs
	node scripts/check_repository_policy.mjs $(POLICY_ARGS)
	node --test scripts/check_frontend_ci_artifacts.test.mjs

policy-test:
	node --test scripts/check_repository_policy.test.mjs

policy-check:
	node scripts/check_repository_policy.mjs $(POLICY_ARGS)

ci-artifacts-test:
	node --test scripts/check_frontend_ci_artifacts.test.mjs
