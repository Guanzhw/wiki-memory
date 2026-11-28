"""Private subprocess entry for unchanged upstream checkers and reference solutions."""

import importlib.util
import json
import sys
from pathlib import Path


def main():
    operation, work_argument, vendor_argument, relative, *extra = sys.argv[1:]
    workdir, vendor = Path(work_argument), Path(vendor_argument)
    sys.path.insert(0, str(vendor))
    spec = importlib.util.spec_from_file_location("official_task_module", vendor / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if operation == "apply":
        result = module.apply(workdir)
    elif operation == "grade":
        (oracle,) = extra
        result = module.check(workdir, vendor / oracle)
    else:
        raise ValueError(f"Unknown operation: {operation}")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
