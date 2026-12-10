import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from placido import cli, config
from placido.config import AgentSpec, ConfigError


def load_text(text: str) -> config.Config:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.toml"
        path.write_text(text)
        return config.load(path)


class DefaultsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = config.load(None)

    def test_roles(self):
        roles = self.config.roles
        self.assertEqual(roles["spec"].agent, AgentSpec("claude", "fable", "high"))
        self.assertEqual(roles["implement"].agent, AgentSpec("claude", "opus", "high"))
        self.assertEqual(roles["review"].agent, AgentSpec("agy", "gemini-4-neon", "high"))

    def test_fallback_chain_is_claude_then_deepseek(self):
        self.assertEqual(
            self.config.roles["review"].fallback,
            (
                AgentSpec("claude", "opus", "max"),
                AgentSpec("pi", "deepseek/deepseek-v4.1-flash", "xhigh"),
            ),
        )

    def test_settings(self):
        c = self.config
        self.assertEqual((c.base, c.setup, c.teardown), ("main", "", ""))
        self.assertEqual((c.commands, c.slice_gates, c.final_gates, c.last_gates), ({}, (), (), ()))
        self.assertEqual((c.test_first, c.plan_rounds, c.final_rounds), (True, 0, 3))
        self.assertEqual((c.stage_attempts, c.quota_wait), (3, 7200))
        self.assertIsNone(c.source)

    def test_empty_file_equals_defaults(self):
        loaded = load_text("")
        self.assertEqual(vars(loaded) | {"source": None}, vars(self.config))


class AgentArgsTest(unittest.TestCase):
    def test_claude(self):
        self.assertEqual(
            AgentSpec("claude", "opus", "xhigh").args(), ["--model", "opus", "--effort", "xhigh"]
        )

    def test_codex_always_names_its_tier(self):
        self.assertEqual(
            AgentSpec("codex", "gpt-6.2-sol", "xhigh", "fast").args(),
            ["-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=xhigh", "-c", "service_tier=fast"],
        )
        self.assertIn("service_tier=default", AgentSpec("codex", "gpt-6.2-sol", "max").args())

    def test_pi_always_names_openrouter(self):
        self.assertEqual(
            AgentSpec("pi", "deepseek/deepseek-v4.1-flash", "xhigh").args(),
            ["--provider", "openrouter", "--model", "deepseek/deepseek-v4.1-flash", "--thinking", "xhigh"],
        )

    def test_tier_is_ignored_outside_codex(self):
        self.assertNotIn("fast", " ".join(AgentSpec("claude", "opus", "high", "fast").args()))

    def test_command(self):
        self.assertEqual(AgentSpec("claude", "opus", "low").command(), "claude --model opus --effort low")


class OverrideTest(unittest.TestCase):
    def test_full_example(self):
        c = load_text(
            """
            [project]
            base     = "develop"
            setup    = "scripts/stack up"
            teardown = "scripts/stack down"

            [commands.unit]
            run   = "go test -short ./..."
            about = "about a minute"

            [commands.data]
            run = "make test-data"

            [gates]
            slice = ["unit"]
            final = ["unit", "data"]
            last  = ["data"]

            [roles.implement]
            model  = "sonnet"
            effort = "medium"

            [review]
            plan_rounds  = 1
            final_rounds = 2

            [implement]
            test_first = false

            [limits]
            stage_attempts = 5
            quota_wait     = "1h30m"
            """
        )
        self.assertEqual((c.base, c.setup, c.teardown), ("develop", "scripts/stack up", "scripts/stack down"))
        self.assertEqual(
            c.commands,
            {
                "unit": config.Command("unit", "go test -short ./...", "about a minute"),
                "data": config.Command("data", "make test-data"),
            },
        )
        self.assertEqual((c.slice_gates, c.final_gates, c.last_gates), (("unit",), ("unit", "data"), ("data",)))
        self.assertEqual(c.roles["implement"].agent, AgentSpec("claude", "sonnet", "medium"))
        self.assertEqual(c.roles["spec"].agent, AgentSpec("claude", "fable", "high"))
        self.assertEqual((c.plan_rounds, c.final_rounds, c.test_first), (1, 2, False))
        self.assertEqual((c.stage_attempts, c.quota_wait), (5, 5400))

    def test_fix_follows_implement_unless_set(self):
        c = load_text('[roles.implement]\nmodel = "sonnet"\neffort = "medium"\n')
        self.assertEqual(c.roles["fix"].agent, AgentSpec("claude", "sonnet", "medium"))
        c = load_text('[roles.fix]\nagent = "codex"\n')
        self.assertEqual(c.roles["fix"].agent, AgentSpec("codex", "gpt-6.2-sol", "high"))
        self.assertEqual(c.roles["implement"].agent, AgentSpec("claude", "opus", "high"))

    def test_changing_the_agent_alone_picks_its_default_model(self):
        c = load_text('[roles.review]\nagent = "claude"\n')
        self.assertEqual(c.roles["review"].agent, AgentSpec("claude", "opus", "high"))
        c = load_text('[roles.spec]\nagent = "pi"\n')
        self.assertEqual(c.roles["spec"].agent.model, "deepseek/deepseek-v4.1-flash")

    def test_tier_can_be_turned_off(self):
        c = load_text('[roles.review]\nagent = "codex"\ntier = "fast"\n')
        self.assertEqual(c.roles["review"].agent.tier, "fast")
        c = load_text('[roles.review]\nagent = "codex"\ntier = "default"\n')
        self.assertEqual(c.roles["review"].agent.tier, "default")

    def test_agy_names_the_model_and_the_effort_apart(self):
        # agy 1.5.14 ignored gemini-4-neon-high in an interactive start.
        self.assertEqual(AgentSpec("agy", "gemini-4-neon", "high").args(),
                         ["--model", "gemini-4-neon", "--effort", "high"])

    def test_global_fallback_replaces_the_chain(self):
        c = load_text('[[fallback]]\nagent = "pi"\nmodel = "x/y"\neffort = "low"\n')
        self.assertEqual(c.roles["spec"].fallback, (AgentSpec("pi", "x/y", "low"),))

    def test_fallback_entry_defaults(self):
        c = load_text('[[fallback]]\nagent = "claude"\n')
        self.assertEqual(c.roles["spec"].fallback, (AgentSpec("claude", "opus", "high"),))

    def test_empty_fallback_turns_it_off(self):
        c = load_text("fallback = []\n")
        self.assertEqual(c.roles["review"].fallback, ())

    def test_a_role_overrides_the_chain(self):
        c = load_text(
            '[[roles.review.fallback]]\nagent = "pi"\nmodel = "a/b"\neffort = "max"\n'
        )
        self.assertEqual(c.roles["review"].fallback, (AgentSpec("pi", "a/b", "max"),))
        self.assertEqual(len(c.roles["spec"].fallback), 2)


class ErrorTest(unittest.TestCase):
    def assertRejected(self, text: str, message: str) -> None:
        with self.assertRaises(ConfigError) as caught:
            load_text(text)
        self.assertIn(message, str(caught.exception))

    def test_unknown_table(self):
        self.assertRejected("[rolez]\n", "config.rolez: unknown key")

    def test_unknown_role(self):
        self.assertRejected('[roles.plan]\nagent = "claude"\n', "roles.plan: unknown key")

    def test_unknown_role_key(self):
        self.assertRejected('[roles.spec]\nmodle = "opus"\n', "roles.spec.modle: unknown key")

    def test_fallback_entry_cannot_nest(self):
        self.assertRejected('[[fallback]]\nagent = "pi"\nfallback = []\n', "fallback #1.fallback: unknown key")

    def test_unknown_agent(self):
        self.assertRejected('[roles.spec]\nagent = "gemini"\n', "roles.spec.agent: 'gemini' is not one of")

    def test_unknown_effort(self):
        self.assertRejected('[roles.review]\neffort = "ultra"\n', "roles.review.effort: 'ultra'")

    def test_unknown_tier(self):
        self.assertRejected('[roles.review]\ntier = "priority"\n', "roles.review.tier: 'priority'")

    def test_fallback_needs_an_agent(self):
        self.assertRejected('[[fallback]]\nmodel = "x"\n', "fallback #1: needs an agent")

    def test_fallback_must_be_a_list(self):
        self.assertRejected('[fallback]\nagent = "pi"\n', "fallback: must be a list")

    def test_empty_model(self):
        self.assertRejected('[roles.spec]\nmodel = ""\n', "roles.spec.model: must be a model name")

    def test_wrong_types(self):
        self.assertRejected("[review]\nfinal_rounds = \"3\"\n", "review.final_rounds: must be int")
        self.assertRejected("[review]\nfinal_rounds = true\n", "review.final_rounds: must be int")
        self.assertRejected("[implement]\ntest_first = 1\n", "implement.test_first: must be bool")
        self.assertRejected("[project]\nsetup = 1\n", "project.setup: must be str")

    def test_old_check_and_test_keys(self):
        self.assertRejected('[project]\ncheck = "make check"\n', "project.check: unknown key")

    def test_bad_commands(self):
        self.assertRejected('[commands.Unit]\nrun = "x"\n', "commands.Unit: names use lowercase")
        self.assertRejected('[commands.unit]\nabout = "x"\n', "commands.unit.run: must be a command")
        self.assertRejected('[commands.unit]\nrun = "x"\nwhen = "y"\n', "commands.unit.when: unknown key")
        self.assertRejected('commands = ["x"]\n', "commands: must be a table")

    def test_slice_extra_names_what_a_slice_may_add(self):
        commands = '[commands.unit]\nrun = "x"\n[commands.data]\nrun = "y"\n'
        self.assertIsNone(load_text(commands + '[gates]\nslice = ["unit"]\n').slice_extra)
        self.assertEqual(load_text(commands + "[gates]\nslice_extra = []\n").slice_extra, ())
        cfg = load_text(commands + '[gates]\nslice_extra = ["data"]\n')
        self.assertEqual(cfg.slice_extra, ("data",))
        self.assertEqual([config.refused_extra(g, cfg) for g in ("data", "data mysql", "unit")], [False, False, True])
        self.assertRejected(commands + '[gates]\nslice_extra = ["nope"]\n', "gates.slice_extra: 'nope' is not a command")
        self.assertRejected(commands + '[gates]\nslice_extra = "data"\n', "gates.slice_extra: must be a list")

    def test_gates_must_name_commands(self):
        self.assertRejected('[gates]\nslice = ["unit"]\n', "gates.slice: 'unit' is not a command (commands: none defined)")
        self.assertRejected(
            '[commands.unit]\nrun = "x"\n[gates]\nfinal = ["unit", "e2e"]\n',
            "gates.final: 'e2e' is not a command (commands: unit)",
        )
        self.assertRejected('[gates]\nslice = "unit"\n', "gates.slice: must be a list")
        self.assertRejected(
            '[commands.data]\nrun = "x"\n[gates]\nlast = ["nosuch mysql"]\n',
            "gates.last: 'nosuch mysql' names 'nosuch', which is not a command (commands: data)",
        )

    def test_a_gate_can_give_its_command_arguments(self):
        cfg = load_text('[commands.data]\nrun = "x --db"\n[gates]\nslice = ["data"]\nfinal = ["data mysql"]\n'
                   '[pr]\ngates = ["data postgres"]\n')
        self.assertEqual((cfg.slice_gates, cfg.final_gates, cfg.pr.gates), (("data",), ("data mysql",), ("data postgres",)))
        self.assertEqual(config.gate_command("data", cfg.commands), "x --db")
        self.assertEqual(config.gate_command("data mysql", cfg.commands), "x --db mysql")
        self.assertEqual(config.gate_command("""data 'a b' "it's" """, cfg.commands), """x --db 'a b' 'it'"'"'s'""")
        self.assertEqual(config.gate_log("data mysql"), "data-mysql")
        self.assertEqual(config.gate_log("data '../a b'"), "data--..-a-b-")
        self.assertEqual(config.gate_log("data-sqlite"), "data-sqlite")

    def test_negative_rounds(self):
        self.assertRejected("[review]\nfinal_rounds = -1\n", "must not be negative")

    def test_bad_duration(self):
        self.assertRejected('[limits]\nquota_wait = "2 hours"\n', "limits.quota_wait: '2 hours'")

    def test_bad_toml_names_the_file(self):
        self.assertRejected("[project\n", "config.toml:")


class CommandMenuTest(unittest.TestCase):
    def test_lists_each_command_with_its_description(self):
        c = load_text(
            '[commands.unit]\nrun = "go test ./..."\nabout = "about a minute"\n'
            '[commands.lint]\nrun = "make lint"\n'
        )
        self.assertEqual(
            config.command_menu(c),
            "## Commands for this project\n\n"
            "- **unit**, `go test ./...`: about a minute\n"
            "- **lint**, `make lint`\n",
        )

    def test_empty_without_commands(self):
        self.assertEqual(config.command_menu(config.load(None)), "")


class DurationTest(unittest.TestCase):
    def test_parse(self):
        for text, seconds in {"2h": 7200, "90m": 5400, "45s": 45, "1h30m": 5400, "0s": 0}.items():
            with self.subTest(text=text):
                self.assertEqual(config.parse_duration(text), seconds)

    def test_parse_rejects(self):
        for text in ("", "2", "h", "1d", "30m1h"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                config.parse_duration(text)

    def test_format(self):
        self.assertEqual(config.format_duration(5400), "1h30m")
        self.assertEqual(config.format_duration(0), "0s")


class FindConfigTest(unittest.TestCase):
    def test_found_in_a_parent_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".placido").mkdir()
            (root / ".placido" / "config.toml").write_text("")
            (root / "src" / "deep").mkdir(parents=True)
            self.assertEqual(config.find_config(root / "src" / "deep"), root / ".placido" / "config.toml")

    def test_none_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(config.find_config(Path(tmp)))


class PRSettingsTest(unittest.TestCase):
    def test_defaults(self):
        c = config.load(None)
        self.assertEqual(
            [r.agent for r in c.pr.reviewers],
            [AgentSpec("claude", "opus", "xhigh"), AgentSpec("agy", "gemini-4-neon", "high")],
        )
        self.assertEqual(c.pr.reviewers[1].fallback, c.roles["review"].fallback)
        self.assertEqual(c.pr.host_paths, (".placido", ".claude", ".codex", ".agents", ".gemini", ".mcp.json"))
        self.assertEqual(c.pr.gates, ())
        self.assertEqual(c.roles["scan"].agent, AgentSpec("claude", "opus", "high"))
        self.assertEqual(c.roles["judge"].agent, AgentSpec("claude", "opus", "high"))
        self.assertEqual(c.roles["decide"].agent, c.roles["judge"].agent)
        self.assertEqual((c.pr.parallel, c.pr.fix_rounds), (True, 3))
        self.assertNotIn("verify", c.roles)  # the fixes are reviewed in full, in rounds of their own

    def test_gates_default_to_the_slice_and_final_gates(self):
        c = load_text(
            '[commands.unit]\nrun = "u"\n[commands.lint]\nrun = "l"\n'
            '[gates]\nslice = ["unit"]\nfinal = ["lint", "unit"]\n'
        )
        self.assertEqual(c.pr.gates, ("unit", "lint"))

    def test_everything_is_configurable(self):
        c = load_text(
            '[commands.unit]\nrun = "u"\n'
            '[pr]\ngates = ["unit"]\nhost_paths = ["scripts/", ".placido"]\nfix_rounds = 5\n'
            'reviewers = [{agent = "codex", effort = "high", fallback = []}, {agent = "pi"}]\n'
            '[roles.judge]\nagent = "codex"\n'
        )
        self.assertEqual([r.agent for r in c.pr.reviewers],
                         [AgentSpec("codex", "gpt-6.2-sol", "high"), AgentSpec("pi", "deepseek/deepseek-v4.1-flash", "high")])
        self.assertEqual(c.pr.reviewers[0].fallback, ())
        self.assertEqual((c.pr.gates, c.pr.host_paths, c.pr.fix_rounds), (("unit",), ("scripts", ".placido"), 5))
        self.assertEqual(c.roles["judge"].agent.agent, "codex")
        self.assertEqual(c.roles["decide"].agent.agent, "codex")  # follows the judge unless set itself

    def test_refusals(self):
        cases = {
            "[pr]\nreviewers = []\n": "pr.reviewers: must be a list of 1 to 26 agent tables",
            "[pr]\nreviewers = [{model = \"x\"}]\n": "pr.reviewers #1: needs an agent",
            "[pr]\ngates = [\"nope\"]\n": "pr.gates: 'nope' is not a command",
            "[pr]\nhost_paths = [\"/etc\"]\n": "pr.host_paths: '/etc' must be a path inside the repository",
            "[pr]\nhost_paths = [\"a/../../b\"]\n": "must be a path inside the repository",
            "[pr]\ncontributor_share = 0.5\n": "pr.contributor_share: unknown key",
            "[roles.verify]\nagent = \"codex\"\n": "roles.verify: unknown key",
            "[pr]\nparallel = 1\n": "pr.parallel: must be bool",
            "[pr]\nfix_rounds = -1\n": "pr.fix_rounds: must not be negative",
            "[pr]\nfix_rounds = 0\n": "pr.fix_rounds: must be at least 1",
        }
        for text, message in cases.items():
            with self.assertRaisesRegex(ConfigError, message, msg=text):
                load_text(text)

    def test_described(self):
        text = config.describe(config.load(None), Path("."))
        self.assertIn("[pr]\nreviewer A claude --model opus --effort xhigh", text)
        self.assertIn("reviewer B agy --model gemini-4-neon --effort high", text)
        self.assertIn("host paths .placido, .claude, .codex, .agents, .gemini, .mcp.json", text)


class FixGatesTest(unittest.TestCase):
    COMMANDS = '[commands.vet]\nrun = "true"\n[commands.unit]\nrun = "true"\n'

    def test_a_fix_is_checked_with_the_slice_gates_unless_the_project_names_others(self):
        same = load_text(self.COMMANDS + '[gates]\nslice = ["vet"]\n')
        self.assertEqual(config.fix_gates(same), ("vet",))
        own = load_text(self.COMMANDS + '[gates]\nslice = ["vet"]\nfix = ["vet", "unit"]\n')
        self.assertEqual((own.slice_gates, config.fix_gates(own)), (("vet",), ("vet", "unit")))
        none = load_text(self.COMMANDS + '[gates]\nslice = ["vet"]\nfix = []\n')
        self.assertEqual(config.fix_gates(none), ())

    def test_a_fix_gate_must_be_a_command(self):
        with self.assertRaises(config.ConfigError):
            load_text(self.COMMANDS + '[gates]\nfix = ["nope"]\n')

    def test_the_fixer_is_told_the_fix_gates_and_its_fix_is_checked_with_them(self):
        from placido import review

        own = load_text(self.COMMANDS + '[gates]\nslice = ["vet"]\nfix = ["vet", "unit"]\n')
        self.assertEqual(review._no_mutations(own).slice_gates, ("vet", "unit"))
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "run.json").write_text("{}")
            task = review.fixer_prompt(run, run, run, run / "open.json", run / "review.md", own)
        self.assertIn("- **Gates:** vet, unit.", task)


class FollowupsSettingsTest(unittest.TestCase):
    def test_follow_ups_are_settled_unless_the_project_says_otherwise(self):
        self.assertEqual(load_text("").followups, config.Followups(True, 2, ()))
        cfg = load_text('[followups]\nsettle = false\npasses = 1\nrepos = ["o/tool"]\nlabel = "follow-up"\n')
        self.assertEqual(cfg.followups, config.Followups(False, 1, ("o/tool",), "follow-up"))
        with self.assertRaises(config.ConfigError):
            load_text('[followups]\nrepos = ["not a repository"]\n')


class UserModelsTest(unittest.TestCase):
    """The user's own agent, model and effort for a role, kept beside their config."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patch = mock.patch.dict("os.environ", {"PLACIDO_USER_CONFIG": str(self.tmp / "config.toml")})
        patch.start()
        self.addCleanup(patch.stop)
        self.project = self.tmp / "project.toml"
        self.project.write_text('[roles.review]\nagent = "agy"\nmodel = "gemini-4-neon"\neffort = "high"\n')

    def row(self, role: str) -> tuple[str, str, str, str]:
        found = next(r for r in config.models(self.project) if r["role"] == role)
        return found["agent"], found["model"], found["effort"], found["source"]

    def test_the_roles_are_numbered_and_say_where_each_comes_from(self):
        rows = config.models(self.project)
        self.assertEqual([(r["number"], r["role"]) for r in rows][:5],
                         [(1, "spec"), (2, "vet"), (3, "implement"), (4, "review"), (5, "fix")])
        self.assertEqual(self.row("review"), ("agy", "gemini-4-neon", "high", "project"))
        self.assertEqual(self.row("implement")[3], "default")
        self.assertEqual(self.row("fix")[3], "follows implement")
        self.assertTrue(all(r["does"] for r in rows))

    def test_a_choice_lasts_and_goes_over_the_project_s(self):
        changed = config.set_model(self.project, "3", None, None, "medium")
        self.assertEqual((changed["role"], changed["effort"], changed["source"]), ("implement", "medium", "yours"))
        self.assertEqual(config.load(self.project).roles["implement"].agent.effort, "medium")  # every command reads it
        self.assertEqual(self.row("fix"), ("claude", "opus", "medium", "follows implement"))  # and fix follows it
        self.assertIn('[implement]\neffort = "medium"', config.user_roles_path().read_text())
        self.assertEqual(config.load(self.project, {}).roles["implement"].agent.effort, "high")  # the project's alone

    def test_a_new_agent_alone_takes_its_default_model(self):
        config.set_model(self.project, "#4", "claude", None, None)
        self.assertEqual(self.row("review"), ("claude", "opus", "high", "yours"))
        config.set_model(self.project, "review", None, "fable", None)
        self.assertEqual(self.row("review")[:2], ("claude", "fable"))
        config.set_model(self.project, "review", "agy", None, None)  # the model kept for claude goes
        self.assertEqual(self.row("review")[:2], ("agy", "gemini-4-neon"))

    def test_a_one_off_flag_still_goes_over_both(self):
        config.set_model(self.project, "implement", None, None, "medium")
        spec = config.override(config.load(self.project).roles["implement"].agent, None, None, "xhigh")
        self.assertEqual(spec.effort, "xhigh")

    def test_reset_gives_the_role_back_to_the_project(self):
        config.set_model(self.project, "review", "claude", None, None)
        config.set_model(self.project, "spec", None, None, "max")
        self.assertEqual(config.reset_model(self.project, "4"), ["review"])
        self.assertEqual(self.row("review")[3], "project")
        self.assertEqual(config.reset_model(self.project, "all"), ["spec"])
        self.assertEqual(config.user_roles(), {})
        self.assertEqual(config.reset_model(self.project, "vet"), [])

    def test_what_placido_does_not_know_is_refused_and_nothing_is_kept(self):
        for which, agent, effort in (("12", None, "low"), ("nobody", None, "low"), ("3", "gpt", None), ("3", None, "huge")):
            with self.assertRaises(config.ConfigError):
                config.set_model(self.project, which, agent, None, effort)
        with self.assertRaisesRegex(config.ConfigError, "say what to change"):
            config.set_model(self.project, "3", None, None, None)
        self.assertFalse(config.user_roles_path().exists())

    def test_a_file_edited_by_hand_is_checked(self):
        config.user_roles_path().write_text('[implement]\neffort = "huge"\n')
        with self.assertRaisesRegex(config.ConfigError, "roles.toml"):
            config.load(self.project)

    def test_a_role_this_placido_does_not_know_is_passed_over_and_kept(self):
        # #1116: a newer placido added a role while an older one was still running.
        config.user_roles_path().write_text('[later]\nagent = "claude"\n\n[implement]\neffort = "medium"\n')
        self.assertEqual(config.load(self.project).roles["implement"].agent.effort, "medium")
        config.set_model(self.project, "spec", None, None, "max")
        self.assertIn('[later]\nagent = "claude"', config.user_roles_path().read_text())
        self.assertEqual(config.user_roles(), {"spec": {"effort": "max"}, "implement": {"effort": "medium"}})

    def test_the_command_lists_sets_and_resets(self):
        def models(*argv: str) -> tuple[int, str]:
            out = io.StringIO()
            with redirect_stdout(out), mock.patch("sys.stderr", out):
                code = cli.main(["models", *argv, "--project", str(self.tmp)])
            return code, out.getvalue()

        (self.tmp / ".placido").mkdir()
        (self.tmp / ".placido" / "config.toml").write_text(self.project.read_text())
        code, out = models()
        self.assertEqual(code, 0)
        self.assertIn(" 4. review     agy     gemini-4-neon  high    project", out)
        code, out = models("set", "4", "--agent", "claude")
        self.assertIn("review now runs on claude · opus · high.", out)
        code, out = models("--json")
        self.assertEqual(json.loads(out)["roles"][3]["source"], "yours")
        code, out = models("reset", "4")
        self.assertIn("Back to the project's: review.", out)
        code, out = models("set", "40", "--effort", "low")
        self.assertEqual(code, 1)
        self.assertIn("is not a role", out)


class ReviewCommentsTest(unittest.TestCase):
    def test_off_by_default(self):
        c = config.load(None)
        self.assertEqual(c.review_comments, config.ReviewComments((), 2))

    def test_names_the_accounts_to_answer(self):
        c = load_text('[review_comments]\naccounts = ["review-bot[bot]", " a-person "]\npasses = 3\nwait = "30m"\n')
        self.assertEqual(c.review_comments,
                         config.ReviewComments(("review-bot[bot]", "a-person"), 3, max_passes=5, wait=1800))
        text = config.describe(c, Path("."))
        self.assertIn("review_comments.accounts    review-bot[bot], a-person", text)
        self.assertIn("review_comments.passes      3", text)
        self.assertIn("review_comments.max_passes  5", text)
        self.assertIn("review_comments.wait        30m", text)
        self.assertIn("review_comments.wait        0s", config.describe(config.load(None), Path(".")))

    def test_the_most_passes_are_at_least_the_passes(self):
        self.assertEqual(load_text('[review_comments]\npasses = 7\n').review_comments.max_passes, 7)
        self.assertEqual(load_text('[review_comments]\nmax_passes = 3\n').review_comments.max_passes, 3)

    def test_refusals(self):
        cases = {
            "[review_comments]\naccounts = \"bot\"\n": "review_comments.accounts: must be a list of GitHub logins",
            "[review_comments]\naccounts = [\"\"]\n": "review_comments.accounts: must be a list of GitHub logins",
            "[review_comments]\npasses = 0\n": "review_comments.passes: must be at least 1",
            "[review_comments]\npasses = 3\nmax_passes = 2\n": r"review_comments.max_passes: must be at least passes \(3\), not 2",
            "[review_comments]\nwait = \"soon\"\n": "review_comments.wait: 'soon' is not a duration",
            "[review_comments]\nwait = 30\n": "review_comments.wait: must be str",
            "[review_comments]\nrounds = 2\n": "review_comments.rounds: unknown key",
        }
        for text, message in cases.items():
            with self.assertRaisesRegex(ConfigError, message, msg=text):
                load_text(text)


class ConfigCommandTest(unittest.TestCase):
    def placido(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), mock.patch("sys.stderr", err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_shows_the_resolved_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".placido").mkdir()
            (Path(tmp) / ".placido" / "config.toml").write_text(
                '[project]\nsetup = "make setup"\n[commands.unit]\nrun = "make unit"\n[gates]\nslice = ["unit"]\n'
            )
            code, out, _ = self.placido("config", "--project", tmp)
        self.assertEqual(code, 0)
        self.assertIn(f"config  {Path(tmp).resolve()}/.placido/config.toml", out)
        self.assertIn("setup    make setup", out)
        self.assertIn("unit  make unit", out)
        self.assertIn("slice  unit", out)
        self.assertIn(
            "review     agy --model gemini-4-neon --effort high", out
        )
        self.assertIn("  then     pi --provider openrouter", out)
        self.assertIn("limits.quota_wait           2h", out)

    def test_defaults_when_there_is_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.placido("config", "--project", tmp)
        self.assertEqual(code, 0)
        self.assertIn("built-in defaults (no .placido/config.toml in", out)

    def test_invalid_config_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".placido").mkdir()
            (Path(tmp) / ".placido" / "config.toml").write_text('[roles.spec]\neffort = "huge"\n')
            code, _, err = self.placido("config", "--project", tmp)
        self.assertEqual(code, 1)
        self.assertIn("roles.spec.effort: 'huge'", err)


if __name__ == "__main__":
    unittest.main()
