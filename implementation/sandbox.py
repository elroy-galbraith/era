# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import os
import subprocess
import tempfile
import uuid
import json
from typing import Any, Optional, Tuple

import sys

class Sandbox:
  """Sandbox for executing generated code."""

  def run(
      self,
      program: str,
      function_to_run: str,
      test_input: str,
      timeout_seconds: int,
  ) -> tuple[Any, bool]:
    """Returns `function_to_run(test_input)` and whether execution succeeded."""
    raise NotImplementedError(
        'Must provide a sandbox for executing untrusted code.')


class LocalSandbox(Sandbox):
  """Runs generated code in a subprocess on the local machine.

  WARNING: This provides NO isolation from the host. It executes untrusted,
  model-generated code as the current user. Only use it on inputs you trust
  (e.g. local experimentation), never in a shared or production setting.
  """

  # Sentinel printed by the runner so we can locate the JSON result even if the
  # program writes its own output to stdout.
  _RESULT_MARKER = '__FUTS_SANDBOX_RESULT__'

  def run(
      self,
      program: str,
      function_to_run: str,
      test_input: str,
      timeout_seconds: int,
  ) -> Tuple[Any, bool]:
    """Executes `program`, calls `function_to_run(test_input)`, returns result.

    The result is serialized to JSON, so it must be JSON-serializable
    (numpy arrays are converted to lists before serialization).
    """
    runner = f"""
import json, sys

{program}

def _futs_main():
    result = {function_to_run}({test_input!r} if {test_input!r} != 'None' else None)
    try:
        import numpy as np
        if isinstance(result, np.ndarray):
            result = result.tolist()
    except ImportError:
        pass
    print({self._RESULT_MARKER!r} + json.dumps(list(result) if hasattr(result, '__iter__') and not isinstance(result, (str, bytes, dict)) else result))

_futs_main()
"""
    # Write the runner to a temp file rather than passing it via `-c`; injected
    # data (e.g. an entire CSV) can exceed the OS command-line length limit.
    runner_path = os.path.join(
        tempfile.gettempdir(), f'futs_runner_{uuid.uuid4().hex}.py')
    try:
      with open(runner_path, 'w') as f:
        f.write(runner)
      completed = subprocess.run(
          [sys.executable, runner_path],
          capture_output=True,
          text=True,
          timeout=timeout_seconds,
      )
    except subprocess.TimeoutExpired:
      return f'Timed out after {timeout_seconds}s', False
    finally:
      try:
        os.remove(runner_path)
      except OSError:
        pass

    if completed.returncode != 0:
      return completed.stderr.strip() or 'Non-zero exit', False

    marker_idx = completed.stdout.rfind(self._RESULT_MARKER)
    if marker_idx == -1:
      return 'No result produced', False

    payload = completed.stdout[marker_idx + len(self._RESULT_MARKER):].strip()
    try:
      return json.loads(payload), True
    except json.JSONDecodeError as e:
      return f'Could not decode result: {e}', False

