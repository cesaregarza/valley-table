"""Synthetic, offline contract tests for research/profiles.py."""

import importlib.util
import pathlib
import tempfile
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "research" / "profiles.py"
SPEC = importlib.util.spec_from_file_location("valley_profiles", SCRIPT)
profiles = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(profiles)
_real_build = profiles.build


def _fixed_build(*args, **kwargs):
    kwargs.setdefault("as_of", "2026-12-18")
    return _real_build(*args, **kwargs)


profiles.build = _fixed_build

CATALOG = {
    "branches": [
        {"id": "R01", "name": "Mesa North", "brand": "Mesa", "street": "1 Main", "city": "McAllen"},
        {"id": "R02", "name": "Mesa South", "brand": "Mesa", "street": "1 Main", "city": "McAllen"},
        {"id": "R03", "name": "Cedar Cafe", "street": "9 Oak", "city": "Edinburg"},
    ]
}
SOURCE = "https://mesa-example.com/menu"
SOCIAL = "https://instagram.com/mesa"


def evidence(url=SOURCE):
    return [{"source_url": url, "relation": "owner", "observed_at": "2026-12-18T10:00:00Z"}]


def profile(pid="p-brand", *, state="verified", scope="brand", branches=None, url=SOCIAL, kind="social", platform="instagram", action="set", owner_match=None):
    value = {
        "id": pid,
        "scope": scope,
        "branch_ids": branches or ["R01", "R02"],
        "kind": kind,
        "url": url,
        "review_state": state,
        "reviewed_at": "2026-12-18T10:00:00Z",
        "last_successful_check": "2026-12-18T10:01:00Z",
        "evidence": evidence(),
        "action": action,
    }
    if platform:
        value["platform"] = platform
    if owner_match:
        value["owner_match"] = owner_match
    return value


def observation(oid="o-hours", field="hours", branches=None, value=None, *, source=SOURCE, state="verified", action="set", replaces=None, effective="2026-12-18", observed="2026-12-18T10:05:00Z", generic=False):
    if value is None:
        value = {"weekly": {day: "09:00-17:00" for day in profiles.WEEKDAYS}}
    result = {
        "id": oid,
        "field": field,
        "affected_branch_ids": branches or ["R01"],
        "source_url": source,
        "published_at": "2026-12-18T09:00:00Z",
        "observed_at": observed,
        "effective_from": effective,
        "review_state": state,
        "reviewed_at": "2026-12-18T10:06:00Z",
        "action": action,
        "value": value,
    }
    if replaces:
        result["replaces"] = replaces
    if generic:
        result["generic_promotion"] = True
    return result


class ProfileContract(unittest.TestCase):
    def test_zero_profile_coverage_and_canonical_permalink(self):
        result = profiles.build({"branches": []})
        self.assertEqual(result["coverage"]["catalog_branches"], 0)
        result = profiles.build({"branches": [CATALOG["branches"][0]]})
        self.assertEqual(result["catalog"][0]["permalink"], "/place/R01")

    def test_chain_profile_branch_post_same_address_and_public_allowlist(self):
        raw_profiles = {"profiles": [
            profile(),
            profile("p-menu", scope="branch", branches=["R01"], kind="menu", platform=None, url=SOURCE),
            profile("p-uncertain", state="uncertain", owner_match="uncertain", url="https://instagram.com/mesa-fake"),
            profile("p-lookalike", state="verified", owner_match="lookalike", url="https://instagram.com/mesa-lookalike"),
        ]}
        raw_observations = {"observations": [
            observation(),
            observation("o-menu", "menu", value={"available": True, "menu_url": SOURCE}),
            observation("o-status", "operating_status", branches=["R02"], value={"status": "open"}),
        ]}
        result = profiles.build(CATALOG, raw_profiles, raw_observations)
        public = profiles.public_projection(result)
        self.assertEqual(result["coverage"]["catalog_branches"], 3)
        self.assertEqual(result["coverage"]["uncertain_profiles"], 1)
        self.assertEqual([item["id"] for item in public["branches"]], ["R01", "R02", "R03"])
        self.assertEqual(len(public["branches"][0]["profiles"]), 2)
        self.assertEqual(public["branches"][1]["profiles"][0]["scope"], "brand")
        self.assertEqual(public["branches"][2]["profiles"], [])
        self.assertNotIn("evidence", str(public))

    def test_failed_duplicate_and_generic_do_not_advance_dates(self):
        first = observation()
        duplicate = observation("o-duplicate", observed="2026-12-19T10:05:00Z")
        failed = observation("o-failed", state="failed", observed="2026-12-20T10:05:00Z")
        promo = observation("o-promo", state="verified", generic=True, observed="2026-12-21T10:05:00Z")
        result = profiles.build(CATALOG, observations_raw={"observations": [first, duplicate, failed, promo]})
        self.assertEqual(result["coverage"]["duplicate_observations_ignored"], 1)
        self.assertEqual(result["coverage"]["failed_or_rejected_observations"], 2)
        self.assertEqual(result["current"]["R01"]["hours"]["observed_at"], first["observed_at"].replace(".000", ""))
        replay = profiles.build(CATALOG, observations_raw={"observations": [first, duplicate, failed, promo]}, previous=result)
        self.assertEqual(result["coverage"], replay["coverage"])

    def test_correction_conflict_and_durable_history(self):
        original = observation(branches=["R01", "R02"])
        changed = observation("o-change", value={"weekly": {day: "10:00-18:00" for day in profiles.WEEKDAYS}}, source="https://other-example.com/hours")
        correction = observation("o-correction", value={"weekly": {day: "11:00-19:00" for day in profiles.WEEKDAYS}}, action="correct", replaces="o-hours", observed="2026-12-19T10:05:00Z")
        result = profiles.build(CATALOG, observations_raw={"observations": [original, changed]})
        self.assertNotIn("hours", result["current"]["R01"])
        self.assertEqual(result["coverage"]["conflicting_fields_held"], 1)
        result = profiles.build(CATALOG, observations_raw={"observations": [original, correction]}, previous=result)
        self.assertEqual(result["current"]["R01"]["hours"]["observation_id"], "o-correction")
        self.assertEqual(result["current"]["R02"]["hours"]["observation_id"], "o-hours")
        self.assertEqual(len(result["observations"]), 3)

    def test_as_of_does_not_activate_future_or_expired_temporary_status(self):
        open_status = observation("o-open", "operating_status", value={"status": "open"}, effective="2026-12-01")
        future_close = observation("o-future", "operating_status", value={"status": "temporarily_closed"}, effective="2026-12-20", action="correct", replaces="o-open")
        future_close["effective_to"] = "2026-12-22"
        current = profiles.build(CATALOG, observations_raw={"observations": [open_status, future_close]}, as_of="2026-12-18")
        self.assertEqual(current["current"]["R01"]["operating_status"]["value"]["status"], "open")
        expired_close = observation("o-expired", "operating_status", value={"status": "temporarily_closed"}, effective="2026-12-10", action="correct", replaces="o-open")
        expired_close["effective_to"] = "2026-12-12"
        current = profiles.build(CATALOG, observations_raw={"observations": [open_status, expired_close]}, as_of="2026-12-18")
        self.assertEqual(current["current"]["R01"]["operating_status"]["value"]["status"], "open")

    def test_move_does_not_carry_branch_claims_and_catalog_addition_is_safe(self):
        first = profiles.build(CATALOG, {"profiles": [profile("p-branch", scope="branch", branches=["R01"], kind="website", platform=None, url="https://mesa-example.com") ]}, {"observations": [observation(branches=["R01", "R02"])]})
        moved_catalog = {"branches": [dict(item) for item in CATALOG["branches"]]}
        moved_catalog["branches"][0]["street"] = "2 New Main"
        moved_catalog["branches"].append({"id": "R04", "name": "New Tenant", "street": "1 Main", "city": "McAllen"})
        second = profiles.build(moved_catalog, previous=first)
        self.assertNotIn("hours", second["current"]["R01"])
        self.assertEqual(second["current"]["R02"]["hours"]["observation_id"], "o-hours")
        self.assertEqual(second["catalog"][-1]["id"], "R04")
        self.assertEqual(second["catalog"][0]["permalink"], "/place/R01")
        replay = profiles.build(moved_catalog, previous=second)
        self.assertNotIn("hours", replay["current"]["R01"])
        self.assertEqual(replay["current"]["R02"]["hours"]["observation_id"], "o-hours")
        self.assertEqual(profiles.public_projection(replay)["branches"][0]["profiles"], [])
        replay_input = profiles.build(
            moved_catalog,
            {"profiles": [profile("p-branch", scope="branch", branches=["R01"], kind="website", platform=None, url="https://mesa-example.com")]},
            {"observations": [observation(branches=["R01", "R02"]) ]},
            previous=second,
        )
        self.assertNotIn("hours", replay_input["current"]["R01"])
        self.assertEqual(replay_input["current"]["R02"]["hours"]["observation_id"], "o-hours")
        self.assertEqual(profiles.public_projection(replay_input)["branches"][0]["profiles"], [])
        replacement = observation(
            "o-new-address",
            source="https://new-address-example.com/hours",
            value={"weekly": {day: "10:00-18:00" for day in profiles.WEEKDAYS}},
        )
        refreshed = profiles.build(moved_catalog, observations_raw={"observations": [replacement]}, previous=second)
        self.assertEqual(refreshed["current"]["R01"]["hours"]["observation_id"], "o-new-address")
        self.assertEqual(refreshed["coverage"]["conflicting_fields_held"], 0)
        refreshed_empty = profiles.build(moved_catalog, previous=refreshed)
        self.assertEqual(refreshed_empty["current"]["R01"]["hours"]["observation_id"], "o-new-address")
        self.assertEqual(refreshed_empty["coverage"], refreshed["coverage"])

    def test_moved_branch_correction_does_not_suppress_shared_target(self):
        original = observation(branches=["R01", "R02"])
        correction = observation(
            "o-r01-correction",
            branches=["R01"],
            action="correct",
            replaces="o-hours",
            value={"weekly": {day: "10:00-18:00" for day in profiles.WEEKDAYS}},
        )
        initial = profiles.build(CATALOG, observations_raw={"observations": [original, correction]})
        self.assertEqual(initial["current"]["R02"]["hours"]["observation_id"], "o-hours")
        moved_catalog = {"branches": [dict(item) for item in CATALOG["branches"]]}
        moved_catalog["branches"][0]["street"] = "2 New Main"
        moved = profiles.build(moved_catalog, previous=initial)
        self.assertEqual(moved["current"]["R02"]["hours"]["observation_id"], "o-hours")
        self.assertNotIn("hours", moved["current"]["R01"])

    def test_previous_identity_and_output_paths_are_protected(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.build({"branches": [dict(CATALOG["branches"][0], street="moved")]}, previous=profiles.build(CATALOG))
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "same.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(profiles.ProfileError):
                profiles.run(path, out_path=path)
            catalog_path = pathlib.Path(directory) / "catalog.json"
            catalog_path.write_text('{"branches":[]}', encoding="utf-8")
            public_path = pathlib.Path(directory) / "public.json"
            public_path.write_text("existing", encoding="utf-8")
            out_path = pathlib.Path(directory) / "new.json"
            with self.assertRaises(profiles.ProfileError):
                profiles.run(catalog_path, out_path=out_path, public_path=public_path)
            self.assertFalse(out_path.exists())

    def test_verified_source_removal_is_reviewable_and_publicly_withheld(self):
        initial = profiles.build(CATALOG, {"profiles": [profile()]})
        removed = profile(action="remove")
        result = profiles.build(CATALOG, {"profiles": [removed]}, previous=initial)
        self.assertEqual(result["coverage"]["verified_profiles"], 0)
        self.assertEqual(len(result["profile_history"]), 2)
        self.assertEqual(profiles.public_projection(result)["branches"][0]["profiles"], [])
        replay = profiles.build(CATALOG, {"profiles": [profile()]}, previous=result)
        self.assertEqual(profiles.public_projection(replay)["branches"][0]["profiles"], [])

    def test_handle_rename_is_a_new_reviewed_event_and_replay_is_stable(self):
        initial = profiles.build(CATALOG, {"profiles": [profile()]})
        renamed = profile(url="https://instagram.com/mesa-new-handle")
        changed = profiles.build(CATALOG, {"profiles": [renamed]}, previous=initial)
        self.assertIn("mesa-new-handle", profiles.public_projection(changed)["branches"][0]["profiles"][0]["url"])
        replay = profiles.build(CATALOG, {"profiles": [profile()]}, previous=changed)
        self.assertIn("mesa-new-handle", profiles.public_projection(replay)["branches"][0]["profiles"][0]["url"])
        self.assertEqual(changed["coverage"], replay["coverage"])


if __name__ == "__main__":
    unittest.main()
