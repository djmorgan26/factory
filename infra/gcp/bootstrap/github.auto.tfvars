# Not secret: identifiers for this repository. Private values go in terraform.tfvars.
github_owner         = "djmorgan26"
github_owner_id      = "42153918"
github_repository    = "factory"
github_repository_id = "1499399454"
github_reviewer_ids  = [42153918]
required_checks = [
  "checks (ubuntu-latest)",
  "checks (windows-latest)",
  "gitleaks",
  "analyze (actions)",
  "analyze (python)",
  "CodeQL",
]
