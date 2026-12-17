# hexitec-detector
HEXITEC Detector control and DAQ Software applications

### Installing the control package

The control package needs odin-control 1.x (`~=1.6.2`, from PyPI). Install odin-data's Python package separately, with `--no-deps`: its 1.x releases require an unpinned odin-control git URL, which now resolves to 2.x and conflicts with that pin.

```
pip install -e control/
pip install --no-deps "odin-data @ git+https://github.com/odin-detector/odin-data.git@1.10.2#subdirectory=python"
```

### GitHub Actions

![example branch parameter](https://github.com/stfc-aeg/hexitec-detector/actions/workflows/data_unit_tests.yml/badge.svg)
![example branch parameter](https://github.com/stfc-aeg/hexitec-detector/actions/workflows/control_unit_tests.yml/badge.svg)