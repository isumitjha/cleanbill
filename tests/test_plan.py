"""Destructive plan, through planguard: the rules come from base, values are never shown."""

import json

from conftest import check, run

from cleanbill import cli

SECRET = "SECRET-VALUE-7f3a"
RULES = '[[protect]]\ntype = "aws_db_instance"\nreason = "Customer data"\n'


def resource(address, kind, actions, reason=""):
    entry = {
        "address": address,
        "mode": "managed",
        "type": kind,
        "name": address.rsplit(".", 1)[1],
        "change": {
            "actions": actions,
            "before": {"password": SECRET, "name": SECRET},
            "after": None if actions == ["delete"] else {"password": SECRET},
        },
    }
    if reason:
        entry["action_reason"] = reason
    return entry


def plan(tmp_path, *entries):
    path = tmp_path / "plan.json"
    data = {"format_version": "1.2", "variables": {"db_password": {"value": SECRET}}}
    path.write_text(json.dumps(data | {"resource_changes": list(entries)}))
    return path


DELETE_DB = (
    "aws_db_instance.main",
    "aws_db_instance",
    ["delete"],
    "delete_because_no_resource_config",
)


def test_deleting_a_protected_resource_fails(repo, tmp_path):
    repo.commit({"planguard.toml": RULES}, "Protect databases")
    repo.branch("pr")
    path = plan(
        tmp_path, resource(*DELETE_DB), resource("aws_s3_bucket.logs", "aws_s3_bucket", ["create"])
    )
    found = check(run(f"--plan-json={path}"), "plan")
    assert found["status"] == "fail"
    assert (
        found["why"]
        == "1 change to protected resources blocked (1 create, 1 delete; 1 protected resource)."
    )
    assert found["evidence"] == [
        {
            "level": "fail",
            "message": "delete aws_db_instance.main: its resource block was removed, and "
            "prevent_destroy goes with it; protected by type aws_db_instance: Customer data",
            "resource": "aws_db_instance.main",
        }
    ]


def test_no_value_from_the_plan_reaches_any_output(repo, tmp_path):
    repo.commit({"planguard.toml": RULES}, "Protect databases")
    repo.branch("pr")
    path = plan(tmp_path, resource(*DELETE_DB))
    outputs = [tmp_path / name for name in ("r.json", "r.md", "r.sarif")]
    status = cli.main(
        [
            "check",
            "--base=main",
            f"--plan-json={path}",
            f"--json={outputs[0]}",
            f"--markdown={outputs[1]}",
            f"--sarif={outputs[2]}",
        ]
    )
    assert status == 0
    for output in outputs:
        assert SECRET not in output.read_text()


def test_rules_added_by_the_change_itself_are_not_used(repo, tmp_path):
    repo.branch("pr")
    repo.commit({"planguard.toml": RULES}, "Add rules")
    found = check(run(f"--plan-json={plan(tmp_path, resource(*DELETE_DB))}"), "plan")
    assert (found["status"], found["why"]) == (
        "not run",
        "No planguard.toml on base, so no resource is protected.",
    )


def test_a_weakened_rule_in_the_change_does_not_count(repo, tmp_path):
    repo.commit({"planguard.toml": RULES}, "Protect databases")
    repo.branch("pr")
    repo.commit({"planguard.toml": '[[protect]]\ntype = "nothing_real"\n'}, "Loosen the rules")
    found = check(run(f"--plan-json={plan(tmp_path, resource(*DELETE_DB))}"), "plan")
    assert found["status"] == "fail"


def test_an_allowed_deletion_is_listed_as_a_warning(repo, tmp_path):
    repo.commit({"planguard.toml": RULES}, "Protect databases")
    repo.branch("pr")
    allow = '[[allow]]\naddress = "aws_db_instance.main"\nreason = "Moved to the new cluster"\n'
    repo.commit({"planguard-allow.toml": allow}, "Allow the move")
    found = check(run(f"--plan-json={plan(tmp_path, resource(*DELETE_DB))}"), "plan")
    assert found["status"] == "warn"
    assert found["evidence"][0]["message"].endswith(
        "allowed by planguard-allow.toml: Moved to the new cluster"
    )


def test_no_plan_means_the_check_is_skipped(repo):
    repo.branch("pr")
    found = check(run(), "plan")
    assert (found["status"], found["why"]) == ("skipped", "No plan given (--plan-json).")


def test_an_invalid_plan_did_not_run(repo, tmp_path):
    repo.commit({"planguard.toml": RULES}, "Protect databases")
    repo.branch("pr")
    path = tmp_path / "plan.json"
    path.write_text('{"not": "a plan"}')
    found = check(run(f"--plan-json={path}"), "plan")
    assert found["status"] == "not run"
    assert "is not a plan" in found["why"]
