import os
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("SECRET_KEY", "test-only-secret")
os.environ.setdefault("INSTALL_ID", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

from fastapi import HTTPException
from docker.errors import APIError
from api.projects import _get_owned, safe_upload_filename, flatten_single_project_root
from app import docker_runner
from app.zip_safe import safe_extract


class DeploymentSafetyTests(unittest.TestCase):
    def test_upload_filename_discards_client_path(self):
        self.assertEqual(
            safe_upload_filename("../../opt/lofi/frontend/index.html"),
            "index.html",
        )
        self.assertEqual(safe_upload_filename(r"..\..\secret.py"), "secret.py")
        self.assertEqual(safe_upload_filename("\x00\n"), "upload")

    def test_entrypoint_must_resolve_inside_project(self):
        with tempfile.TemporaryDirectory() as project_dir, tempfile.NamedTemporaryFile() as outside:
            with open(os.path.join(project_dir, "main.py"), "w", encoding="utf-8") as entry:
                entry.write("print('ok')")

            self.assertEqual(docker_runner._safe_entrypoint(project_dir, "main.py"), "main.py")
            with self.assertRaises(HTTPException):
                docker_runner._safe_entrypoint(project_dir, "../../" + os.path.basename(outside.name))

    def test_entrypoint_is_passed_as_argument_not_shell_source(self):
        payload = "main.py; touch /tmp/lofi-injected"
        command = docker_runner._run_cmd("python", payload)
        self.assertEqual(command[-1], payload)
        self.assertNotIn(payload, command[2])
        self.assertIn('"$1"', command[2])
        self.assertIn('python3 -m venv', command[2])
        self.assertIn('--upgrade pip', command[2])
        self.assertIn('set -eu', command[2])


    def test_node_dependencies_fail_fast_and_use_project_volume(self):
        command = docker_runner._run_cmd("node", "index.js")
        self.assertIn("set -eu", command[2])
        self.assertIn("npm install --include=dev --prefix /app", command[2])
        self.assertIn("npm ci --include=dev --prefix /app", command[2])
        self.assertIn("--cache /tmp/lofi-npm-cache", command[2])
        self.assertEqual(command[-1], "index.js")


    def test_zip_single_enclosing_folder_is_flattened(self):
        with tempfile.TemporaryDirectory() as root:
            inner = os.path.join(root, "my-project")
            os.makedirs(inner)
            with open(os.path.join(inner, "main.py"), "w", encoding="utf-8") as file:
                file.write("print('ok')")
            self.assertTrue(flatten_single_project_root(root))
            self.assertTrue(os.path.isfile(os.path.join(root, "main.py")))
            self.assertFalse(os.path.exists(inner))

    def test_zip_extraction_rejects_parent_paths(self):
        with tempfile.TemporaryDirectory() as root:
            archive_path = os.path.join(root, "bad.zip")
            destination = os.path.join(root, "project")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("../escaped.txt", "no")

            with self.assertRaises(HTTPException):
                safe_extract(archive_path, destination)

            self.assertFalse(os.path.exists(os.path.join(root, "escaped.txt")))

    def test_project_published_port_is_loopback_only(self):
        with tempfile.TemporaryDirectory() as project_dir:
            with open(os.path.join(project_dir, "main.py"), "w", encoding="utf-8") as entry:
                entry.write("print('ok')")
            mock_client = Mock()
            mock_client.api.create_container.side_effect = [
                {"Id": "first-container"},
                {"Id": "container-id"},
            ]
            mock_client.api.start.side_effect = [APIError("port is already allocated"), None]
            with patch.object(docker_runner, "find_free_port", side_effect=[20000, 20001]), \
                 patch.object(docker_runner, "client", mock_client):
                container_id, host_port = docker_runner.run_container(
                    project_dir, "python", "main.py", "sample-project", {},
                )

        self.assertEqual((container_id, host_port), ("container-id", 20001))
        self.assertEqual(
            mock_client.api.create_host_config.call_args_list[1].kwargs["port_bindings"],
            {"8080/tcp": ("127.0.0.1", 20001)},
        )
        self.assertEqual(
            mock_client.api.create_host_config.call_args.kwargs["network_mode"],
            docker_runner.settings.DOCKER_NETWORK,
        )
        mock_client.api.remove_container.assert_called_once_with("first-container", force=True)
        mock_client.images.get.assert_not_called()

    def test_project_container_carries_both_ownership_labels(self):
        with tempfile.TemporaryDirectory() as project_dir:
            with open(os.path.join(project_dir, "main.py"), "w", encoding="utf-8") as entry:
                entry.write("print('ok')")
            mock_client = Mock()
            mock_client.api.create_container.return_value = {"Id": "container-id"}
            with patch.object(docker_runner, "find_free_port", return_value=20010), \
                 patch.object(docker_runner, "client", mock_client):
                docker_runner.run_container(project_dir, "python", "main.py", "labelled-project", {})

        labels = mock_client.api.create_container.call_args.kwargs["labels"]
        self.assertEqual(labels["io.lofi.component"], "project")
        self.assertEqual(labels["io.lofi.installation"], docker_runner.settings.INSTALL_ID)
        self.assertTrue(labels["io.lofi.installation"])  # never blank — would defeat uninstall safety
        self.assertEqual(mock_client.api.create_container.call_args.kwargs["user"], f"{os.getuid()}:{os.getgid()}")
        self.assertEqual(mock_client.api.create_container.call_args.kwargs["environment"]["HOME"], "/tmp/lofi-home")

    def test_project_container_keeps_stdin_open_for_interactive_input(self):
        with tempfile.TemporaryDirectory() as project_dir:
            with open(os.path.join(project_dir, "main.py"), "w", encoding="utf-8") as entry:
                entry.write("name = input('Name: ')\nprint(name)")
            mock_client = Mock()
            mock_client.api.create_container.return_value = {"Id": "interactive-container"}
            with patch.object(docker_runner, "find_free_port", return_value=20011), \
                 patch.object(docker_runner, "client", mock_client):
                docker_runner.run_container(project_dir, "python", "main.py", "interactive", {})
        kwargs = mock_client.api.create_container.call_args.kwargs
        self.assertIs(kwargs["stdin_open"], True)
        self.assertIs(kwargs["tty"], False)

    def test_stdin_sends_text_to_running_container(self):
        class FakeSocket:
            def __init__(self):
                self.sent = None
            def sendall(self, data):
                self.sent = data

        class FakeResponse:
            def __init__(self, sock):
                self._sock = sock
                self.closed = False
            def close(self):
                self.closed = True

        fake_socket = FakeSocket()
        attached = FakeResponse(fake_socket)
        container = Mock(status="running")
        container.reload.return_value = None
        mock_client = Mock()
        mock_client.containers.get.return_value = container
        mock_client.api.attach_socket.return_value = attached
        with patch.object(docker_runner, "client", mock_client):
            docker_runner.send_stdin("interactive-container", "hello world")
        self.assertEqual(fake_socket.sent, b"hello world\n")
        self.assertTrue(attached.closed)
        mock_client.api.attach_socket.assert_called_once_with(
            "interactive-container",
            params={"stdin": 1, "stream": 1, "stdout": 0, "stderr": 0},
        )

    def test_stdin_rejects_empty_or_oversized_input(self):
        with self.assertRaises(HTTPException) as empty:
            docker_runner.send_stdin("container", "")
        self.assertEqual(empty.exception.status_code, 400)
        with self.assertRaises(HTTPException) as oversized:
            docker_runner.send_stdin("container", "x" * 8193)
        self.assertEqual(oversized.exception.status_code, 413)

    def test_stdin_rejects_stopped_container(self):
        mock_client = Mock()
        container = Mock(status="exited")
        mock_client.containers.get.return_value = container
        with patch.object(docker_runner, "client", mock_client):
            with self.assertRaises(HTTPException) as raised:
                docker_runner.send_stdin("stopped-container", "hello")
        self.assertEqual(raised.exception.status_code, 409)
        mock_client.api.attach_socket.assert_not_called()

    def test_runtime_images_are_namespaced_per_installation(self):
        for image in docker_runner.BASE_IMAGE.values():
            self.assertIn(docker_runner.settings.INSTALL_ID, image)

    def test_project_lookup_hides_another_users_project(self):
        project = SimpleNamespace(owner_id=2)
        db = Mock()
        db.query.return_value.filter_by.return_value.first.return_value = project
        user = SimpleNamespace(id=1, is_admin=False)

        with self.assertRaises(HTTPException) as raised:
            _get_owned(db, user, 123)

        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
