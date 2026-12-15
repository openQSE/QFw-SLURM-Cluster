import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sqd_runner", ROOT / "run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.bundle = self.root / "bundle"
        self.bundle.mkdir()
        shutil.copytree(ROOT / "cwl", self.bundle / "cwl")
        for name in ("settings.json", "streamflow.yml"):
            shutil.copyfile(ROOT / name, self.bundle / name)
        for name in ("sampler.py", "solver"):
            (self.bundle / name).touch()
        inputs = {key: {"class": "File", "path": path} for key, path in
                  (("fcidump", "cwl/data/h2.FCIDUMP"), ("config", "settings.json"),
                   ("sampler", "sampler.py"), ("solver", "solver"))}
        (self.bundle / "inputs.yml").write_text(yaml.safe_dump(inputs))
        self.run = self.root / "run"
        self.run.mkdir()

    def test_configuration_uses_the_static_cwl_loop(self):
        path, count = runner.configure(self.bundle, self.run)
        config = yaml.safe_load(path.read_text())
        workflow_path = Path(config["workflows"]["sqd"]["config"]["file"])
        self.assertEqual(workflow_path, self.bundle / "cwl/main.cwl")
        self.assertEqual(list(self.run.glob("*.cwl")), [])
        workflow = yaml.safe_load(workflow_path.read_text())
        self.assertEqual(workflow["cwlVersion"], "v1.2")
        self.assertEqual(set(workflow["steps"]), {"prepare", "iteration"})
        self.assertEqual(workflow["steps"]["prepare"]["run"], "prepare.cwl")
        iteration = workflow["steps"]["iteration"]
        self.assertEqual(iteration["in"]["state"], "prepare/state")
        self.assertEqual(iteration["in"]["completed_iterations"], {"default": 0})
        self.assertEqual(iteration["requirements"]["cwltool:Loop"], {
            "loopWhen": "$(inputs.completed_iterations < inputs.iterations)",
            "loop": {"state": "next_state", "completed_iterations": "iteration_number"},
            "outputMethod": "last",
        })
        self.assertEqual(workflow["outputs"]["result"]["outputSource"], "iteration/next_state")
        self.assertEqual(yaml.safe_load((self.run / "inputs.yml").read_text())["iterations"], count)
        environment = workflow["requirements"]["EnvVarRequirement"]["envDef"]
        self.assertEqual(environment["QFW_SHARED_ROOT"], "/workspace/qfw-container-base")
        self.assertEqual(environment["OMP_NUM_THREADS"], "1")

    def test_native_slurm_bindings_are_shared_by_all_iterations(self):
        path, count = runner.configure(self.bundle, self.run)
        config = yaml.safe_load(path.read_text())
        self.assertEqual(count, 2)
        job = yaml.safe_load((self.run / "inputs.yml").read_text())
        self.assertEqual(set(job), {"fcidump", "config", "sampler", "solver", "iterations"})
        bindings = {item["step"]: item["target"] for item in config["workflows"]["sqd"]["bindings"]}
        self.assertEqual(set(bindings), {
            "/prepare", "/iteration", "/iteration/evaluate/sample", "/iteration/evaluate/solve",
        })
        self.assertEqual(bindings["/iteration/evaluate/sample"], [
            {"deployment": "simulated", "service": "nqwsim", "locations": 1},
            {"deployment": "simulated", "service": "iqm", "locations": 1},
        ])
        self.assertEqual(bindings["/iteration/evaluate/solve"]["deployment"], "classical")
        deployments = config["deployments"]
        self.assertEqual(set(deployments), {"classical", "simulated", "quantum"})
        for name, deployment in deployments.items():
            self.assertEqual(deployment["workdir"], str(self.run / "work" / name))
            self.assertEqual(deployment["config"]["maxConcurrentJobs"], 4)
            self.assertNotIn("wraps", deployment)
            for service in deployment["config"]["services"].values():
                self.assertNotIn("nodelist", service)
                self.assertNotIn("qfw", service)
        sbd = deployments["classical"]["config"]["services"]["sbd"]
        self.assertEqual((sbd["nodes"], sbd["ntasksPerNode"]), ("2", 1))
        templates = []
        for pool, service, qpu in (("simulated", "nqwsim", "nwqsim"),
                                   ("simulated", "iqm", "fake-iqm-20q"),
                                   ("quantum", "iqm", "ornl-iqm-20q")):
            template = Path(deployments[pool]["config"]["services"][service]["file"])
            templates.append(template)
            self.assertIn(f"#SBATCH --qpu={qpu}", template.read_text())
            self.assertIn("#SBATCH --max-shots=4096", template.read_text())
        self.assertEqual(len(set(templates)), 3)

    def test_scatter_evaluates_each_walker_before_gathering_results(self):
        cwl = self.bundle / "cwl"
        iteration = yaml.safe_load((cwl / "iteration.cwl").read_text())["steps"]
        self.assertEqual(set(iteration), {"propose", "evaluate", "select"})
        self.assertEqual(iteration["evaluate"]["scatter"], "request")
        self.assertEqual(iteration["evaluate"]["in"]["request"], "propose/requests")
        walker = yaml.safe_load((cwl / iteration["evaluate"]["run"]).read_text())
        self.assertEqual(walker["steps"]["solve"]["in"]["samples"], "sample/samples")
        self.assertEqual(walker["outputs"]["results"]["outputSource"], "solve/results")
        self.assertEqual(iteration["select"]["in"]["results"], "evaluate/results")

    def test_backend_and_pool_changes_only_require_streamflow_yaml(self):
        from streamflow.config.validator import SfValidator

        path = self.bundle / "streamflow.yml"
        config = yaml.safe_load(path.read_text())
        sampling = next(item for item in config["workflows"]["sqd"]["bindings"]
                        if item["step"] == "/iteration/evaluate/sample")
        definitions = {p: p.read_bytes() for p in (self.bundle / "cwl").rglob("*.cwl")}
        for targets in ([{"deployment": "simulated", "service": "iqm"}],
                        [{"deployment": "quantum", "service": "iqm"}],
                        [{"deployment": "simulated", "service": "nqwsim"},
                         {"deployment": "simulated", "service": "iqm"}],
                        [{"deployment": "simulated", "service": "nqwsim"},
                         {"deployment": "quantum", "service": "iqm"}]):
            with self.subTest(targets=targets):
                sampling["target"] = targets
                path.write_text(yaml.safe_dump(config))
                generated, _ = runner.configure(self.bundle, self.run)
                SfValidator().validate_file(str(generated))
                resolved = yaml.safe_load(generated.read_text())
                bound = next(item for item in resolved["workflows"]["sqd"]["bindings"]
                             if item["step"] == sampling["step"])
                self.assertEqual(bound["target"], targets)
                self.assertEqual({p: p.read_bytes() for p in definitions}, definitions)

    def test_invalid_iteration_count_fails_before_submission(self):
        path = self.bundle / "settings.json"
        config = json.loads(path.read_text())
        config["iterations"] = 0
        path.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError, "iterations"):
            runner.configure(self.bundle, self.run)

    def test_missing_input_fails_before_submission(self):
        (self.bundle / "solver").unlink()
        with self.assertRaises(FileNotFoundError):
            runner.configure(self.bundle, self.run)

    def test_alternative_input_paths_are_relative_to_the_input_file(self):
        directory = self.bundle / "cases"
        directory.mkdir()
        (directory / "settings.json").write_text(json.dumps(dict(walkers=8, iterations=2)))
        inputs = yaml.safe_load((self.bundle / "inputs.yml").read_text())
        for item in inputs.values():
            item["path"] = "../" + item["path"]
        inputs["fcidump"]["path"] = "../cwl/data/h4.FCIDUMP"
        inputs["config"]["path"] = "settings.json"
        (directory / "inputs.yml").write_text(yaml.safe_dump(inputs))
        runner.configure(self.bundle, self.run, "cases/inputs.yml")
        result = yaml.safe_load((self.run / "inputs.yml").read_text())
        self.assertEqual(result["fcidump"]["path"], str(self.bundle / "cwl/data/h4.FCIDUMP"))
        self.assertEqual(result["config"]["path"], str(directory / "settings.json"))
        self.assertEqual(json.loads((self.bundle / "settings.json").read_text())["walkers"], 4)
