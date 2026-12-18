"""
Test Cases for the Hexitec Fem in hexitec.

Christian Angelsen, STFC Detector Systems Software Group
"""

import asyncio
import unittest
import pytest
import re
import os
import time

from odin.adapters.parameter_tree import ParameterTreeError
from hexitec.HexitecFem import HexitecFem, HexitecFemError
from hexitec.adapter import HexitecAdapter

from socket import error as socket_error
from datetime import datetime
from datetime import timezone
import socket
import struct

from unittest.mock import Mock, call, patch, mock_open, MagicMock
import hexitec.ALL_RDMA_REGISTERS as HEX_REGISTERS


# Custom decorator to support testing of asynchronous functions
def async_test(coro):
    def wrapper(*args, **kwargs):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro(*args, **kwargs))
        finally:
            loop.close()
    return wrapper


class FemTestFixture(object):
    """Set up a text fixture."""

    def __init__(self):
        """Initialise object."""
        cwd = os.getcwd()
        base_path_index = cwd.rfind("control")  # i.e. /path/to/hexitec-detector
        repo_path = cwd[:base_path_index - 1]
        self.data_config_path = repo_path + "/data/config/"
        self.control_config_path = cwd + "/test/hexitec/config/"
        self.options = {
            "control_config": f"{self.control_config_path}",
            "fem":
                """
                farm_mode = /some/config.json
                """
        }

        self.config = {
            "farm_mode": "/some/config.json"
        }

        with patch("hexitec.HexitecDAQ.ParameterTree"):
            self.adapter = HexitecAdapter(**self.options)
            self.detector = self.adapter.hexitec  # shortcut, makes assert lines shorter

            with patch("hexitec.HexitecFem.RdmaUDP"):
                self.fem = HexitecFem(self.detector, self.config)
                self.fem.connect()


class TestFem(unittest.TestCase):
    """Unit tests for the fem class."""

    def setUp(self):
        """Set up test fixture for each unit test."""
        self.test_fem = FemTestFixture()
        farm_mode_json = {
            "camera_ctrl_ip": "10.0.1.100",
            "camera_ctrl_mac": "62:00:00:00:01:0A",
            "server_ctrl_port": "61649",
            "camera_ctrl_port": "61648",
            "control_interface": "lo",
            "control_lane": "1",
            "data1_interface": "lo",
            "data1_lane": "2",
            "data2_interface": "lo",
            "data2_lane": "3",
            "farm_server_1_ip": "10.0.1.2",
            "farm_server_1_mac": "5c:6f:69:f8:57:d0",
            "farm_camera_1_ip": "10.0.1.101",
            "farm_camera_1_mac": "62:00:00:00:01:0B",
            "farm_server_2_ip": "10.0.1.3",
            "farm_server_2_mac": "5c:6f:69:f8:a3:e0",
            "farm_camera_2_ip": "10.0.1.102",
            "farm_camera_2_mac": "62:00:00:00:01:0C",
            "farm_target_ip": "10.0.1.2 10.0.1.3",
            "farm_target_mac": "5c:6f:69:f8:57:d0 5c:6f:69:f8:a3:e0",
            "farm_target_port": "61649 61649"
        }
        self.test_fem.fem.verify_parameters = False
        with patch("json.load") as mock_load:
            with patch("builtins.open", mock_open(read_data="data")):
                # self.test_fem.fem.verify_farm_mode_parameters = Mock()
                mock_load.return_value = farm_mode_json
                self.test_fem.fem.prepare_farm_mode()
        self.test_fem.fem.verify_parameters = True

    def tearDown(self):
        """Tear down test fixture after each unit test."""
        del self.test_fem

    def test_setup_farm_mode_fails(self):
        """Assert function's Exception handling works."""
        with patch("hexitec.HexitecFem.RdmaUDP") as rdma_mock:
            rdma_mock.side_effect = socket_error()
            self.test_fem.fem.data_lane1 = Mock()
            self.test_fem.fem.data_lane1.set_dst_ip.side_effect = socket_error()
            self.test_fem.fem.flag_error = Mock()
            Hex2x6Ctrl = Mock()
            ctrl_lane = Mock()
            # with pytest.raises(socket_error) as exc_info:
            self.test_fem.fem.setup_farm_mode(Hex2x6Ctrl, ctrl_lane)
            self.test_fem.fem.flag_error.assert_called_with("Farm Mode Config failed", "")

    def test_extract_frame_receiver_interface_epac_operating_mode(self):
        """Test extracting frame receiver interface parameters from frameReceiver."""
        value = \
            [
                {
                    "rx_address_list": "192.168.0.27, 130.246.17.170",
                    "rx_ports": "61649,61649"
                },
                {
                    "rx_address_list": "192.168.0.27, 130.246.17.170",
                    "rx_ports": "61651,61651"
                }
            ]
        self.test_fem.fem.parent.operating_mode = "EPAC"
        addresses, ports = self.test_fem.fem.extract_frame_receiver_interfaces(value)
        assert addresses == ['192.168.0.27', '130.246.17.170', '192.168.0.27', '130.246.17.170']
        assert ports == [61649, 61649, 61651, 61651]

    def test_extract_frame_receiver_interface_nxct_operating_mode(self):
        """Test extracting frame receiver interface parameters from frameReceiver."""
        value = \
            [
                {
                    "rx_address": "192.168.0.27",
                    "rx_ports": "61649"
                },
                {
                    "rx_address": "130.246.17.170",
                    "rx_ports": "61651"
                },
                None
            ]
        self.test_fem.fem.parent.operating_mode = "NXCT"
        addresses, ports = self.test_fem.fem.extract_frame_receiver_interfaces(value)
        assert addresses == ['192.168.0.27', '130.246.17.170']
        assert ports == [61649, 61651]

    def test_frame_receiver_interfaces_nxct_and_epac(self):
        """Test one FR's addresses come from rx_address, or rx_address_list in EPAC mode."""
        instance = {"rx_address": "10.0.1.1", "rx_address_list": "10.0.1.1,10.0.2.1",
                    "rx_ports": "61649,61650"}
        self.test_fem.fem.parent.operating_mode = "NXCT"
        assert self.test_fem.fem.frame_receiver_interfaces(instance) == (["10.0.1.1"], [61649, 61650])
        self.test_fem.fem.parent.operating_mode = "EPAC"
        assert self.test_fem.fem.frame_receiver_interfaces(instance) == \
            (["10.0.1.1", "10.0.2.1"], [61649, 61650])

    def test_frame_receiver_lut_inputs_keeps_stopped_frs(self):
        """Test every FR with a (possibly cached) config is a LUT input; never-seen FRs aren't."""
        self.test_fem.fem.parent.operating_mode = "NXCT"
        fr = [{"rx_address": "10.0.2.1", "rx_ports": "61649"}, None,
              {"rx_address": "10.0.1.1", "rx_ports": "61649"}]
        assert self.test_fem.fem.frame_receiver_lut_inputs(fr) == {
            0: (("10.0.2.1",), (61649,)), 2: (("10.0.1.1",), (61649,))}

    def test_extract_frame_receiver_interfaces_includes_stopped_fr(self):
        """Test a stopped FR's cached config stays in the addresses, so the LUTs keep their shape."""
        value = [{"rx_address": "10.0.2.1", "rx_ports": "61649"},
                 {"rx_address": "10.0.1.1", "rx_ports": "61649"}]
        self.test_fem.fem.parent.operating_mode = "NXCT"
        addresses, ports = self.test_fem.fem.extract_frame_receiver_interfaces(value)
        assert addresses == ["10.0.2.1", "10.0.1.1"]
        assert ports == [61649, 61649]

    def test_extract_frame_receiver_interfaces_raises_without_configs(self):
        """Test an error is raised, rather than an empty LUT written, when no FR has a config."""
        self.test_fem.fem.parent.operating_mode = "NXCT"
        with pytest.raises(HexitecFemError, match="no frame receiver configs available"):
            self.test_fem.fem.extract_frame_receiver_interfaces([None, None])

    def test_describe_missing_data_path_names_missing_frs_and_fps(self):
        """Test the warning names stopped FRs (with cached address), never-seen FRs and FPs."""
        fr = [{"rx_address": "10.0.2.1"}, {"rx_address": "10.0.1.1"}, None]
        warning = self.test_fem.fem.describe_missing_data_path(fr, [False, True, False], [True, False, True])
        assert warning == ("Data path incomplete: FR(s) 0 (10.0.2.1), 2 (no config yet, Initialise "
                           "once it connects) not connected; FP(s) 1 not connected. "
                           "Restart them before acquiring")

    def test_check_lane_luts(self):
        """Test lane LUTs must be equal in length and not empty (one NOF_LUT_MODE_ENTRIES)."""
        self.test_fem.fem.check_lane_luts(["10.0.2.1"], ["10.0.1.1"])
        with pytest.raises(HexitecFemError, match="lane LUTs have 1 and 0 entries"):
            self.test_fem.fem.check_lane_luts(["10.0.1.1"], [])
        with pytest.raises(HexitecFemError, match="lane LUTs have 2 and 1 entries"):
            self.test_fem.fem.check_lane_luts(["a", "c"], ["b"])
        with pytest.raises(HexitecFemError, match="lane LUTs have 0 and 0 entries"):
            self.test_fem.fem.check_lane_luts([], [])

    def _check_acquire(self, recorded, fr_config, fr_connected):
        """Run check_farm_mode_receivers with recorded LUT inputs and the given fr adapter data."""
        fem = self.test_fem.fem
        fem.parent.operating_mode = "NXCT"
        fem.farm_mode_receivers = recorded
        daq = fem.parent.daq
        with patch.object(daq, "get_adapter_config", Mock(return_value=fr_config)), \
                patch.object(daq, "get_connection_status", Mock(return_value=fr_connected)):
            fem.check_farm_mode_receivers("acquire data")

    def test_check_farm_mode_receivers_passes_when_luts_match(self):
        """Test the acquire check passes when every FR is in the LUTs with its current config."""
        fr = [{"rx_address": "10.0.2.1", "rx_ports": "61649"}, {"rx_address": "10.0.1.1", "rx_ports": "61649"}]
        recorded = {0: (("10.0.2.1",), (61649,)), 1: (("10.0.1.1",), (61649,))}
        self._check_acquire(recorded, fr, [True, True])

    def test_check_farm_mode_receivers_refuses_fr_not_in_luts(self):
        """Test acquire is refused for a FR never connected when the LUTs were built."""
        fr = [{"rx_address": "10.0.2.1", "rx_ports": "61649"}, {"rx_address": "10.0.1.1", "rx_ports": "61649"}]
        self.test_fem.fem.flag_error = Mock()
        error = "Can't acquire data, farm mode LUTs exclude FR(s) 1; Initialise to rebuild them"
        with pytest.raises(ParameterTreeError, match=re.escape(error)):
            self._check_acquire({0: (("10.0.2.1",), (61649,))}, fr, [True, True])
        self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_check_farm_mode_receivers_refuses_changed_config(self):
        """Test acquire is refused for a FR restarted with a different config."""
        fr = [{"rx_address": "10.0.2.9", "rx_ports": "61649"}, {"rx_address": "10.0.1.1", "rx_ports": "61649"}]
        recorded = {0: (("10.0.2.1",), (61649,)), 1: (("10.0.1.1",), (61649,))}
        self.test_fem.fem.flag_error = Mock()
        with pytest.raises(ParameterTreeError, match=re.escape("don't match the current config of FR(s) 0")):
            self._check_acquire(recorded, fr, [True, True])

    def _run_setup_farm_mode(self, fr, fr_connected, fp_connected):
        """Run setup_farm_mode (Initialise path) for the hdaq layout with the given fr adapter data.

        hdaq: lane 1 on 10.0.2.x, lane 2 on 10.0.1.x; one FR per lane.
        """
        fem = self.test_fem.fem
        fem.connect_only_once = False
        fem.initialise_system = Mock()
        # setup_farm_mode drops its lane references once done: keep our own
        self.lane1, self.lane2 = Mock(), Mock()
        fem.data_lane1, fem.data_lane2 = self.lane1, self.lane2
        fem.triggering_mode = "none"
        fem.parent.operating_mode = "NXCT"
        fem.farm_target_ip = ["10.0.2.1", "10.0.1.1"]
        fem.farm_target_mac = ["9c:69:b4:60:b8:26", "9c:69:b4:60:b8:25"]
        flags = {"fr": fr_connected, "fp": fp_connected}
        daq = fem.parent.daq
        with patch.object(daq, "get_adapter_config", Mock(return_value=fr)), \
                patch.object(daq, "get_connection_status", Mock(side_effect=lambda a: flags[a])), \
                patch("hexitec.HexitecFem.time"), patch("logging.warning") as mock_log:
            fem.setup_farm_mode(Mock(), Mock())
        return mock_log

    HDAQ_FR = [{"rx_address": "10.0.2.1", "rx_ports": "61649"}, {"rx_address": "10.0.1.1", "rx_ports": "61649"}]

    def test_setup_farm_mode_keeps_stopped_fr_on_its_lane(self):
        """Test a FR down at Connect is warned about but stays in its own lane's LUT."""
        mock_log = self._run_setup_farm_mode(self.HDAQ_FR, [False, True], [True, True])
        fem = self.test_fem.fem
        self.lane1.set_lut_mode_ip.assert_called_with(["10.0.2.1"])
        self.lane2.set_lut_mode_ip.assert_called_with(["10.0.1.1"])
        assert fem.farm_mode_receivers == {0: (("10.0.2.1",), (61649,)), 1: (("10.0.1.1",), (61649,))}
        assert fem.data_path_warning.startswith("Data path incomplete: FR(s) 0 (10.0.2.1) not connected")
        mock_log.assert_called_with(fem.data_path_warning)
        fem.initialise_system.assert_called_once()

    def test_setup_farm_mode_complete_data_path(self):
        """Test no warning when the data path is complete."""
        mock_log = self._run_setup_farm_mode(self.HDAQ_FR, [True, True], [True, True])
        assert self.test_fem.fem.data_path_warning == ""
        mock_log.assert_not_called()

    def test_setup_farm_mode_unequal_luts_fail_before_writing(self):
        """Test a FR never seen (no config) gives unequal LUTs: a clear error, nothing written."""
        fem = self.test_fem.fem
        fem.flag_error = Mock()
        self._run_setup_farm_mode([self.HDAQ_FR[0], None], [True, False], [True, True])
        self.lane1.set_lut_mode_ip.assert_not_called()
        fem.initialise_system.assert_not_called()
        assert "lane LUTs have 1 and 0 entries" in fem.flag_error.call_args[0][1]

    def test_stopped_fr_restarted_acquires_without_initialise(self):
        """Test the scenario: FR down at Connect, warned; once restarted, acquire is allowed."""
        fem = self.test_fem.fem
        self._run_setup_farm_mode(self.HDAQ_FR, [False, True], [True, True])
        assert fem.data_path_warning != ""
        # FR 0 restarted with the same config: the LUTs already include it
        self._check_acquire(fem.farm_mode_receivers, self.HDAQ_FR, [True, True])

    def test_describe_missing_data_path_complete(self):
        """Test no warning when every FR is in farm mode and every FP connected."""
        fr = [{"rx_address": "10.0.1.1"}, {"rx_address": "10.0.1.2"}]
        assert self.test_fem.fem.describe_missing_data_path(fr, [0, 1], [True, True]) == ""

    def test_describe_missing_data_path_ignores_unusable_fp_status(self):
        """Test FP status that isn't a boolean (status unavailable) isn't reported missing."""
        fr = [{"rx_address": "10.0.1.1"}]
        assert self.test_fem.fem.describe_missing_data_path(fr, [0], [{"Error": "x"}]) == ""

    def test_check_farm_mode_receivers_skipped_before_farm_mode(self):
        """Test the acquire check does nothing until farm mode has been set up."""
        self.test_fem.fem.farm_mode_receivers = None
        self.test_fem.fem.parent.daq.get_connection_status = Mock(return_value=[True, True])
        self.test_fem.fem.check_farm_mode_receivers("acquire data")

    def test_with_data_path_warning(self):
        """Test any data path warning is appended to a status message."""
        self.test_fem.fem.data_path_warning = ""
        assert self.test_fem.fem._with_data_path_warning("VSRs booted") == "VSRs booted"
        self.test_fem.fem.data_path_warning = "Data path incomplete: x."
        assert self.test_fem.fem._with_data_path_warning("VSRs booted") == \
            "VSRs booted Data path incomplete: x."

    def test_configure_unconfigured_fps_resends_configuration(self):
        """Test the FP configuration is resent when a connected FP has none."""
        daq = self.test_fem.fem.parent.daq
        with patch.object(daq, "unconfigured_frame_processors", Mock(return_value=[1])), \
                patch.object(daq, "commit_configuration", Mock()) as mock_commit:
            self.test_fem.fem.configure_unconfigured_fps()
        mock_commit.assert_called_once()

    def test_configure_unconfigured_fps_leaves_configured_fps(self):
        """Test nothing is resent when every connected FP is configured."""
        daq = self.test_fem.fem.parent.daq
        with patch.object(daq, "unconfigured_frame_processors", Mock(return_value=[])), \
                patch.object(daq, "commit_configuration", Mock()) as mock_commit:
            self.test_fem.fem.configure_unconfigured_fps()
        mock_commit.assert_not_called()

    def test_configure_unconfigured_fps_flags_failure(self):
        """Test a failure resending the FP configuration is flagged, not raised."""
        daq = self.test_fem.fem.parent.daq
        self.test_fem.fem.flag_error = Mock()
        with patch.object(daq, "unconfigured_frame_processors", Mock(return_value=[0])), \
                patch.object(daq, "commit_configuration", Mock(side_effect=Exception("boom"))):
            self.test_fem.fem.configure_unconfigured_fps()
        self.test_fem.fem.flag_error.assert_called_with("Resending FP configuration failed", "boom")

    def test_check_camera_control_link_passes_when_acknowledged(self):
        """Test the control link check enables filtering with a response check."""
        ctrl_lane = Mock()
        self.test_fem.fem.check_camera_control_link(ctrl_lane)
        ctrl_lane.set_filtering.assert_called_once_with(enable=True, response_check=True)

    def test_check_camera_control_link_names_unreachable_camera(self):
        """Test no reply (camera off, control fibre out) is reported as such, not as a lane error."""
        ctrl_lane = Mock()
        ctrl_lane.set_filtering.side_effect = OSError("timed out")
        self.test_fem.fem.camera_ctrl_ip = "10.0.3.2"
        self.test_fem.fem.camera_ctrl_port = 61648
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.check_camera_control_link(ctrl_lane)
        assert str(exc_info.value) == ("No reply from camera at 10.0.3.2:61648 (timed out); "
                                       "check the camera is powered and its control link connected")

    def test_lookup_farm_target_macs_uses_matching_target(self):
        """Test each address gets the MAC paired with its IP, not the MAC at its own index."""
        fem = self.test_fem.fem
        fem.farm_target_ip = ['10.0.1.1', '10.0.2.1', '10.0.1.2']
        fem.farm_target_mac = ['aa:00:00:00:00:01', 'aa:00:00:00:00:02', 'aa:00:00:00:00:03']
        # FR order differs from farm_target_ip order (e.g. a FR down, or files reordered)
        macs = fem.lookup_farm_target_macs(['10.0.1.2', '10.0.1.1'])
        assert macs == ['aa:00:00:00:00:03', 'aa:00:00:00:00:01']

    def test_lookup_farm_target_macs_handles_more_addresses_than_targets(self):
        """Test EPAC's per-FR address lists (more addresses than targets) map correctly."""
        fem = self.test_fem.fem
        fem.farm_target_ip = ['10.0.2.1', '10.0.1.1']
        fem.farm_target_mac = ['64:9d:99:b2:79:b8', '64:9d:99:b2:79:b7']
        addresses = ['10.0.2.1', '10.0.1.1', '10.0.1.1', '10.0.2.1']
        macs = fem.lookup_farm_target_macs(addresses)
        assert macs == ['64:9d:99:b2:79:b8', '64:9d:99:b2:79:b7',
                        '64:9d:99:b2:79:b7', '64:9d:99:b2:79:b8']

    def test_lookup_farm_target_macs_duplicate_target_ip(self):
        """Test an IP listed twice (NXCT node 4 and 8 share 10.0.2.4) maps to a MAC."""
        fem = self.test_fem.fem
        fem.farm_target_ip = ['10.0.1.1', '10.0.2.4', '10.0.2.1', '10.0.2.4']
        fem.farm_target_mac = ['aa:00:00:00:00:01', 'aa:00:00:00:00:04',
                               'aa:00:00:00:00:05', 'aa:00:00:00:00:04']
        macs = fem.lookup_farm_target_macs(['10.0.1.1', '10.0.2.4', '10.0.2.1', '10.0.2.4'])
        assert macs == ['aa:00:00:00:00:01', 'aa:00:00:00:00:04',
                        'aa:00:00:00:00:05', 'aa:00:00:00:00:04']

    def test_lookup_farm_target_macs_reports_unknown_address(self):
        """Test an FR address missing from farm_target_ip raises, naming the address."""
        fem = self.test_fem.fem
        fem.farm_target_ip = ['10.0.1.1']
        fem.farm_target_mac = ['aa:00:00:00:00:01']
        with pytest.raises(HexitecFemError) as exc_info:
            fem.lookup_farm_target_macs(['10.0.1.1', '10.0.9.9'])
        assert "10.0.9.9" in str(exc_info.value)

    def test_lookup_farm_target_macs_nxct_deploy(self):
        """Test the NXCT deploy's farm mode targets against its eight FR rx_addresses."""
        fem = self.test_fem.fem
        fem.farm_target_ip = ("10.0.1.1 10.0.1.2 10.0.1.3 10.0.2.4 "
                              "10.0.2.1 10.0.2.2 10.0.2.3 10.0.2.4").split()
        fem.farm_target_mac = ("5c:6f:69:f8:6b:a0 5c:6f:69:f8:57:d0 5c:6f:69:f8:a3:e0 "
                               "5c:6f:69:f8:7a:11 5c:6f:69:f8:6b:a1 5c:6f:69:f8:57:d1 "
                               "5c:6f:69:f8:a3:e1 5c:6f:69:f8:7a:11").split()
        # All FRs up: same order as the targets, so old and new lookups agree
        assert fem.lookup_farm_target_macs(list(fem.farm_target_ip)) == fem.farm_target_mac
        # Node 1 (10.0.1.1) down: the old index lookup shifted every MAC by one
        macs = fem.lookup_farm_target_macs(fem.farm_target_ip[1:])
        assert macs == fem.farm_target_mac[1:]

    def test_format_farm_mode_lut(self):
        """Test one lane's LUT is formatted as 'ip/mac:port' entries, in order."""
        text = self.test_fem.fem.format_farm_mode_lut(
            ["10.0.1.1", "10.0.1.2"], ["5c:6f:69:f8:6b:a0", "5c:6f:69:f8:57:d0"], [61649, 61650])
        assert text == "10.0.1.1/5c:6f:69:f8:6b:a0:61649, 10.0.1.2/5c:6f:69:f8:57:d0:61650"

    def test_extract_entries_from_string(self):
        """Test extracting entries from space separated string."""
        test_string = "10.0.2.1,10.0.2.2,10.0.2.3"
        list_of_entries = []
        entries = self.test_fem.fem.extract_entries_from_string(test_string, list_of_entries)
        assert entries == ["10.0.2.1", "10.0.2.2", "10.0.2.3"]

    def test_extract_entries_from_string_handles_disconnected_fr(self):
        """Test function handles disconnected frameReceiver."""
        list_of_entries = ["testing"]
        entries = self.test_fem.fem.extract_entries_from_string(None, list_of_entries)
        assert entries == list_of_entries

    def test_connect(self):
        """Assert the connect method creates the rdma as expected."""
        with patch("hexitec.HexitecFem.RdmaUDP") as mock_rdma:
            self.test_fem.fem.server_ctrl_ip = '127.0.0.1'
            self.test_fem.fem.server_ctrl_port = 61649
            self.test_fem.fem.camera_ctrl_ip = '127.0.0.1'
            self.test_fem.fem.camera_ctrl_port = 61648
            self.test_fem.fem.connect()
            mock_rdma.assert_called_with(local_ip='127.0.0.1', local_port=61649,
                                         rdma_ip='127.0.0.1', rdma_port=61648,
                                         udptimeout=2, debug=False, uart_offset=0)

    def test_connect_fails(self):
        """Assert the connect method Exception handling works."""
        with patch("hexitec.HexitecFem.RdmaUDP") as rdma_mock:
            rdma_mock.side_effect = socket_error()
            with pytest.raises(socket_error) as exc_info:
                self.test_fem.fem.connect()
            assert exc_info.type is socket_error
            assert exc_info.value.args[0] == "Failed to setup Control connection: "

    def test_get_log_messages_display_new_messages(self):
        """Test the function displays new messages."""
        datestamp = self.test_fem.fem.create_iso_timestamp()
        log_messages = [(datestamp, 'Operating mode: NXCT.')]
        self.test_fem.fem.last_message_timestamp = "something"
        self.test_fem.fem.get_log_messages("")
        # Test part of timestamp, as milliseconds will not agree anyway
        assert self.test_fem.fem.log_messages[0][:-4] == log_messages[0][:-4]
        assert self.test_fem.fem.log_messages[0][1] == log_messages[0][1]

    def test_get_log_messages_display_all_messages(self):
        """Test the function displays all messages."""
        datestamp = self.test_fem.fem.create_iso_timestamp()
        log_messages = [(datestamp, 'Operating mode: NXCT.')]
        self.test_fem.fem.get_log_messages("")
        # Test part of timestamp, as milliseconds will not agree anyway
        assert self.test_fem.fem.log_messages[0][:-4] == log_messages[0][:-4]
        assert self.test_fem.fem.log_messages[0][1] == log_messages[0][1]

    def test_check_hardware_ready(self):
        """Test function working okay."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.flag_error = Mock()
        self.test_fem.fem.check_hardware_ready("test")
        self.test_fem.fem.flag_error.assert_not_called()

    def test_check_hardware_ready_fails_without_hardware_connection(self):
        """Test function fails when hardware not connected."""
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.flag_error = Mock()
        error = "Can't test without a connection"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.check_hardware_ready("test")
        assert exc_info.value.args[0] == error

    def test_check_hardware_ready_fails_if_hardware_busy(self):
        """Test function fails when hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem.flag_error = Mock()
        error = "Can't test, Hardware busy"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.check_hardware_ready("test")
        assert exc_info.value.args[0] == error
        self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_check_system_initialised(self):
        """Test function working ok."""
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem._set_status_error = Mock()
        self.test_fem.fem.check_system_initialised("")
        self.test_fem.fem._set_status_error.assert_called_with("")

    def test_check_system_initialised_fails_if_system_not_initialised(self):
        """Test function fails if system not initialised."""
        self.test_fem.fem.system_initialised = False
        self.test_fem.fem.flag_error = Mock()
        reason = "test"
        error = f"Can't {reason}, system not initialised"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.check_system_initialised(reason)
        assert exc_info.value.args[0] == error
        self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_environs(self):
        """Test function works ok."""
        self.test_fem.fem.hardware_connected = True
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.environs()
            i = mock_loop.instance()
            i.add_callback.assert_called_with(self.test_fem.fem.read_sensors)

    def test_environs_fails_if_not_connected(self):
        """Test environs fails if no connection established."""
        self.test_fem.fem.hardware_connected = False
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.environs()
        error = "Can't read sensors without a connection"
        assert exc_info.value.args[0] == error
        assert exc_info.type is ParameterTreeError

    def test_environs_fails_if_hardware_busy(self):
        """Test environs fails if hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.environs()
        error = "Can't read sensors, Hardware busy"
        assert exc_info.value.args[0] == error
        assert exc_info.type is ParameterTreeError

    @patch('hexitec.HexitecFem.BoardCfgStatus')
    @async_test
    async def test_read_sensors_including_firmware_info(self, board_status):
        """Test the read_sensors function reads firmware info."""
        with patch("hexitec.HexitecFem.RdmaUDP"):
            self.test_fem.fem.read_firmware_version = True
            self.test_fem.fem.hardware_connected = True
            self.test_fem.fem.hardware_busy = False
            state = "this"
            self.test_fem.fem.parent.software_state = state
            self.test_fem.fem.parent.software_state == "Idle"
            self.test_fem.fem.x10g_rdma = Mock()
            self.test_fem.fem.read_temperatures_humidity_values = Mock()
            self.test_fem.fem.read_pwr_voltages = Mock()
            await self.test_fem.fem.read_sensors()
            assert self.test_fem.fem.environs_in_progress is False
            assert self.test_fem.fem.parent.software_state == state
            assert self.test_fem.fem.read_firmware_version is False
            # Ensure the three firmware version functions called
            board_status.return_value.get_fpga_fw_version.assert_called()
            board_status.return_value.get_fpga_build_date.assert_called()
            board_status.return_value.get_fpga_build_time.assert_called()

    @async_test
    async def test_read_sensors_Exception(self):
        """Test the read_sensors handles Exception."""
        with patch("hexitec.HexitecFem.RdmaUDP"):
            self.test_fem.fem.read_firmware_version = False
            self.test_fem.fem.hardware_connected = True
            self.test_fem.fem.hardware_busy = False
            self.test_fem.fem.read_temperatures_humidity_values = Mock()
            self.test_fem.fem.read_temperatures_humidity_values.side_effect = Exception()
            await self.test_fem.fem.read_sensors()
            error = "Reading sensors failed"
            assert self.test_fem.fem._get_status_error() == error

    @async_test
    async def test_read_sensors_HexitecFemError(self):
        """Test the read_sensors handles HexitecFemError."""
        with patch("hexitec.HexitecFem.RdmaUDP"):
            self.test_fem.fem.read_firmware_version = False
            self.test_fem.fem.hardware_connected = True
            self.test_fem.fem.hardware_busy = False
            self.test_fem.fem.read_temperatures_humidity_values = Mock()
            self.test_fem.fem.read_temperatures_humidity_values.side_effect = HexitecFemError()
            await self.test_fem.fem.read_sensors()
            error = "Failed to read sensors"
            assert self.test_fem.fem._get_status_error() == error
        assert self.test_fem.fem.parent.software_state == "Error"

    @patch('hexitec_vsr.VsrModule')
    def test_disconnect(self, mocked_vsr_module):
        """Test function working okay."""
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.broadcast_VSRs = mocked_vsr_module
        self.test_fem.fem.parent.leak_fault_counter = 1
        rdma = Mock()
        self.test_fem.fem.x10g_rdma = rdma

        self.test_fem.fem.disconnect()
        rdma.close.assert_called()
        mocked_vsr_module.set_leak_detector_fault.assert_called_with(True)
        assert self.test_fem.fem.x10g_rdma is None
        assert self.test_fem.fem.broadcast_VSRs is None
        assert self.test_fem.fem.vsr_list == []

    def test_disconnect_twice(self):
        """Test a second disconnect (e.g. cam_disconnect's retry, then cleanup) is harmless."""
        rdma = Mock()
        self.test_fem.fem.x10g_rdma = rdma
        self.test_fem.fem.disconnect()
        self.test_fem.fem.disconnect()
        rdma.close.assert_called_once_with()
        assert self.test_fem.fem.x10g_rdma is None

    def test_disconnect_without_connection(self):
        """Test disconnect (e.g. cleanup at shutdown) works if never connected."""
        self.test_fem.fem.x10g_rdma = None
        self.test_fem.fem.broadcast_VSRs = None
        self.test_fem.fem.vsr_list = []
        self.test_fem.fem.disconnect()
        assert self.test_fem.fem.x10g_rdma is None

    def test_disconnect_releases_vsrs_before_closing_rdma(self):
        """Test VSR objects are released (their __del__ powers off) before socket closes."""
        order = []

        class FakeVsr:
            def __init__(self, name):
                self.name = name

            def set_leak_detector_fault(self, fault):
                pass

            def __del__(self):
                order.append(self.name)

        rdma = Mock()
        rdma.close.side_effect = lambda: order.append("rdma closed")
        self.test_fem.fem.parent.leak_fault_counter = 0
        self.test_fem.fem.x10g_rdma = rdma
        self.test_fem.fem.broadcast_VSRs = FakeVsr("broadcast")
        self.test_fem.fem.vsr_list = [FakeVsr("vsr1"), FakeVsr("vsr2")]

        self.test_fem.fem.disconnect()

        assert sorted(order[:3]) == ["broadcast", "vsr1", "vsr2"]
        assert order[3:] == ["rdma closed"]

    @patch("hexitec.HexitecFem.RdmaUDP")
    def test_connect_releases_leftover_connection(self, mock_RdmaUDP):
        """Test connect() releases a connection left by a failed attempt before opening."""
        order = []
        old_rdma = Mock()
        old_rdma.close.side_effect = lambda: order.append("old closed")
        mock_RdmaUDP.side_effect = lambda **kwargs: order.append("new opened") or Mock()
        self.test_fem.fem.x10g_rdma = old_rdma
        self.test_fem.fem.broadcast_VSRs = Mock()

        with patch("hexitec.HexitecFem.VsrModule"):
            self.test_fem.fem.connect()

        assert order == ["old closed", "new opened"]
        assert self.test_fem.fem.x10g_rdma is not old_rdma

    @patch("hexitec.HexitecFem.RdmaUDP")
    def test_connect_without_leftover_doesnt_disconnect(self, mock_RdmaUDP):
        """Test a clean connect() doesn't run the disconnect path."""
        self.test_fem.fem.x10g_rdma = None
        self.test_fem.fem.broadcast_VSRs = None
        self.test_fem.fem.vsr_list = []
        self.test_fem.fem.disconnect = Mock()
        with patch("hexitec.HexitecFem.VsrModule"):
            self.test_fem.fem.connect()
        self.test_fem.fem.disconnect.assert_not_called()
        assert len(self.test_fem.fem.vsr_list) == 6

    def test_cleanup(self):
        """Test cleanup function works ok."""
        rdma = self.test_fem.fem.x10g_rdma
        self.test_fem.fem.cleanup()
        rdma.close.assert_called_with()

    def test_set_duration_enable(self):
        """Test set_duration_enable works."""
        self.test_fem.fem.duration_enable = False
        self.test_fem.fem.set_duration_enable(True)
        assert self.test_fem.fem.duration_enable is True

    def test_set_duration(self):
        """Test set_duration works."""
        row_s1 = 5
        s1_sph = 1
        sph_s2 = 5
        self.test_fem.fem.row_s1 = row_s1
        self.test_fem.fem.s1_sph = s1_sph
        self.test_fem.fem.sph_s2 = sph_s2
        self.test_fem.fem.duration_enable = True
        duration = 2
        self.test_fem.fem.calculate_frame_rate()
        self.test_fem.fem.set_duration(duration)
        assert self.test_fem.fem.frame_rate == 7154.079227920547
        assert self.test_fem.fem.number_frames == 14308

    def test_get_health(self):
        """Test obtaining health variable works."""
        health = False
        self.test_fem.fem.health = health
        assert self.test_fem.fem.get_health() is health

    def test_connect_hardware_configures_camera_interfaces(self):
        """Test that every connect starts by configuring the camera interfaces."""
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.configure_camera_interfaces = Mock()
        self.test_fem.fem.connect = Mock()
        self.test_fem.fem.connect_hardware()
        self.test_fem.fem.configure_camera_interfaces.assert_called_once_with()
        # connect() runs later in the chain (setup_farm_mode), not directly
        self.test_fem.fem.connect.assert_not_called()
        assert self.test_fem.fem.hardware_busy is True
        assert self.test_fem.fem.hardware_connected is True

    def test_connect_hardware_already_connected_fails(self):
        """Test that connecting with connection already established is handled."""
        self.test_fem.fem.hardware_connected = True
        e = "Connection already established"
        with pytest.raises(ParameterTreeError, match=e):
            self.test_fem.fem.connect_hardware()
        assert self.test_fem.fem.hardware_connected is True

    @patch("hexitec.HexitecFem.RdmaUDP")
    @patch("hexitec.HexitecFem.UdpCore")
    @patch("hexitec.HexitecFem.IOLoop.instance")
    def test_configure_camera_interfaces(self, mock_ioloop, mock_UdpCore, mock_RdmaUDP):
        """Test function working ok."""
        mocked_loop = MagicMock()
        mock_ioloop.return_value = mocked_loop

        self.test_fem.fem.configure_camera_interfaces()

        mock_RdmaUDP.assert_called_once_with(local_ip=self.test_fem.fem.server_ctrl_ip,
                                             local_port=self.test_fem.fem.server_ctrl_port,
                                             rdma_ip=self.test_fem.fem.camera_ctrl_ip,
                                             rdma_port=self.test_fem.fem.camera_ctrl_port,
                                             multicast=True, debug=False)

        mock_UdpCore.assert_called_once_with(mock_RdmaUDP.return_value, ctrl_flag=True,
                                             iface_name=self.test_fem.fem.control_interface,
                                             qsfp_idx=self.test_fem.fem.control_qsfp_idx,
                                             lane=self.test_fem.fem.control_lane)

        self.assertEqual(self.test_fem.fem.status_message, "Set Control params..")
        # Clutch to avoid flake8 E501 line too long
        config_w_multicast = self.test_fem.fem.configure_control_with_multicast
        mocked_loop.call_later.assert_called_once_with(2, config_w_multicast,
                                                       mock_RdmaUDP.return_value,
                                                       mock_UdpCore.return_value)

    def test_connect_hardware_handles_Exception(self):
        """Test that connecting with hardware handles failure."""
        self.test_fem.fem.parent.daq.commit_configuration = Mock()
        self.test_fem.fem.configure_camera_interfaces = Mock(side_effect=HexitecFemError(""))
        e = "Connection Error"
        with pytest.raises(ParameterTreeError, match=e):
            self.test_fem.fem.connect_hardware()
        assert self.test_fem.fem._get_status_error() == e
        # assert ex
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_hardware_handles_socket_error(self):
        """Test that connecting with hardware handles socket error."""
        self.test_fem.fem.parent.daq.commit_configuration = Mock()
        self.test_fem.fem.configure_camera_interfaces = Mock(side_effect=socket.error(""))
        e = "Connection Socket Error"
        with pytest.raises(ParameterTreeError, match=e):
            self.test_fem.fem.connect_hardware()
        assert self.test_fem.fem._get_status_error() == e
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_hardware_without_farm_mode_prepped(self):
        """Test that connecting without farm mode established is refused with an error."""
        self.test_fem.fem.parent.software_state = "Connecting"
        self.test_fem.fem.farm_mode_prepared = False
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.hardware_busy = False
        e = "Can't connect: farm mode parameters not loaded"
        with pytest.raises(ParameterTreeError, match=e):
            self.test_fem.fem.connect_hardware()
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem._get_status_error() == e
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_hardware_handles_unexpected_exception(self):
        """Test that any exception while connecting clears the busy and connected flags."""
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.configure_camera_interfaces = Mock(side_effect=RuntimeError("boom"))
        with pytest.raises(ParameterTreeError, match="Connection Error: boom"):
            self.test_fem.fem.connect_hardware()
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_chain_failed_while_connecting(self):
        """Test a failure while connecting leaves the system disconnected and not busy."""
        self.test_fem.fem.connect_only_once = True
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem._connect_chain_failed("Setup Data Lane 1", RuntimeError("boom"))
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem._get_status_error() == "Setup Data Lane 1: boom"
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_chain_failed_while_initialising(self):
        """Test a failure while initialising keeps the connection, so user can disconnect."""
        self.test_fem.fem.connect_only_once = False
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem._connect_chain_failed("Farm Mode Config failed", RuntimeError("boom"))
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem.hardware_connected is True
        assert self.test_fem.fem.hardware_busy is False

    def test_connect_chain_failed_keeps_interlocked(self):
        """Test a chain failure doesn't move the system out of Interlocked."""
        self.test_fem.fem.parent.software_state = "Interlocked"
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem._connect_chain_failed("Setup Control", RuntimeError("boom"))
        assert self.test_fem.fem.parent.software_state == "Interlocked"
        assert self.test_fem.fem.hardware_busy is False

    def _assert_connect_failed(self, stage):
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem._get_status_error().startswith(stage)
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def _start_connecting(self):
        self.test_fem.fem.connect_only_once = True
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem.parent.software_state = "Connecting"

    def test_configure_control_with_multicast_handles_any_exception(self):
        """Test an unexpected exception in this callback doesn't leave the system stuck."""
        self._start_connecting()
        ctrl_lane = Mock()
        ctrl_lane.set_dst_mac.side_effect = ValueError("bad mac")
        multicast_rdma = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.configure_control_with_multicast(multicast_rdma, ctrl_lane)
        self._assert_connect_failed("Setup Control")
        multicast_rdma.close.assert_called_once_with()
        mock_loop.instance.return_value.call_later.assert_not_called()

    def test_configure_control_with_multicast_closes_multicast_socket(self):
        """Test multicast connection closed, and next step scheduled, on success."""
        multicast_rdma = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.configure_control_with_multicast(multicast_rdma, Mock())
        multicast_rdma.close.assert_called_once_with()
        mock_loop.instance.return_value.call_later.assert_called_once_with(
            2, self.test_fem.fem.setup_data_lane_1)

    @patch("hexitec.HexitecFem.UdpCore", side_effect=ValueError("bad iface"))
    @patch("hexitec.HexitecFem.RdmaUDP")
    def test_configure_camera_interfaces_closes_socket_on_failure(self, mock_RdmaUDP,
                                                                  mock_UdpCore):
        """Test multicast connection closed if setting up the control lane fails."""
        with pytest.raises(ValueError, match="bad iface"):
            self.test_fem.fem.configure_camera_interfaces()
        mock_RdmaUDP.return_value.close.assert_called_once_with()

    @patch("hexitec.HexitecFem.UdpCore")
    @patch("hexitec.HexitecFem.RdmaUDP")
    def test_setup_data_lane_1_handles_any_exception(self, mock_RdmaUDP, mock_UdpCore):
        """Test an unexpected exception in this callback doesn't leave the system stuck."""
        self._start_connecting()
        mock_UdpCore.return_value.set_filtering.side_effect = struct.error("short response")
        self.test_fem.fem.setup_data_lane_1()
        # set_filtering is the first acknowledged write: reported as the control link stage
        self._assert_connect_failed("Camera control link")
        mock_RdmaUDP.return_value.close.assert_called_once_with()
        assert self.test_fem.fem.data_lane1 is None

    @patch("hexitec.HexitecFem.UdpCore")
    @patch("hexitec.HexitecFem.RdmaUDP")
    def test_setup_data_lane_1_reports_unreachable_camera(self, mock_RdmaUDP, mock_UdpCore):
        """Test camera off or control fibre out is reported as the control link, not data lane 1."""
        self._start_connecting()
        self.test_fem.fem.camera_ctrl_ip = "10.0.3.2"
        self.test_fem.fem.camera_ctrl_port = 61648
        mock_UdpCore.return_value.set_filtering.side_effect = socket.error("timed out")
        self.test_fem.fem.setup_data_lane_1()
        self._assert_connect_failed("Camera control link: No reply from camera at 10.0.3.2:61648 (timed out)")
        mock_RdmaUDP.return_value.close.assert_called_once_with()

    @patch("hexitec.HexitecFem.RdmaUDP", side_effect=socket.error("bind failed"))
    def test_setup_data_lane_1_handles_connection_failure(self, mock_RdmaUDP):
        """Test failing to open the setup connection is handled (nothing to close)."""
        self._start_connecting()
        self.test_fem.fem.setup_data_lane_1()
        self._assert_connect_failed("Setup Data Lane 1")

    @patch("hexitec.HexitecFem.UdpCore", side_effect=KeyError("lane"))
    def test_setup_data_lane_2_handles_any_exception(self, mock_UdpCore):
        """Test an unexpected exception in this callback doesn't leave the system stuck."""
        self._start_connecting()
        setup_rdma = Mock()
        self.test_fem.fem.data_lane1 = Mock()
        self.test_fem.fem.setup_data_lane_2(setup_rdma, Mock())
        self._assert_connect_failed("Setup Data Lane 2")
        setup_rdma.close.assert_called_once_with()
        assert self.test_fem.fem.data_lane1 is None

    def test_setup_farm_mode_handles_any_exception(self):
        """Test an unexpected exception in this callback doesn't leave the system stuck."""
        self._start_connecting()
        self.test_fem.fem.data_lane1 = Mock()
        self.test_fem.fem.data_lane1.set_dst_ip.side_effect = TypeError("bad ip")
        self.test_fem.fem.data_lane2 = Mock()
        setup_rdma = Mock()
        self.test_fem.fem.setup_farm_mode(setup_rdma, Mock())
        self._assert_connect_failed("Farm Mode Config failed")
        setup_rdma.close.assert_called_once_with()
        assert self.test_fem.fem.data_lane1 is None
        assert self.test_fem.fem.data_lane2 is None

    def test_setup_farm_mode_closes_setup_socket_before_initialise(self):
        """Test setup connection closed before the next step uses the main connection."""
        order = []
        setup_rdma = Mock()
        setup_rdma.close.side_effect = lambda: order.append("setup closed")
        self.test_fem.fem.connect_only_once = False      # Initialise path
        self.test_fem.fem.initialise_system = Mock(side_effect=lambda: order.append("init"))
        self.test_fem.fem.data_lane1 = Mock()
        self.test_fem.fem.data_lane2 = Mock()
        self.test_fem.fem.parent.daq.get_adapter_config = Mock(return_value={})
        self.test_fem.fem.extract_frame_receiver_interfaces = Mock(
            return_value=(["10.0.2.1", "10.0.1.1"], [61649, 61649]))
        self.test_fem.fem.farm_target_ip = ["10.0.2.1", "10.0.1.1"]
        self.test_fem.fem.farm_target_mac = ["9c:69:b4:60:b8:26", "9c:69:b4:60:b8:25"]
        self.test_fem.fem.triggering_mode = "none"
        self.test_fem.fem.parent.operating_mode = "NXCT"

        with patch("hexitec.HexitecFem.time"):
            self.test_fem.fem.setup_farm_mode(setup_rdma, Mock())

        assert order == ["setup closed", "init"]
        assert self.test_fem.fem.data_lane1 is None
        assert self.test_fem.fem.data_lane2 is None

    def test_cam_connect_completed_handles_fp_configuration_exception(self):
        """Test FP configuration failure after connecting flags error, stays connected."""
        self.test_fem.fem.parent.daq.commit_configuration = Mock(side_effect=RuntimeError("fp"))
        self.test_fem.fem.connect_only_once = False
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem.parent.software_state = "Connecting"
        self.test_fem.fem.cam_connect_completed()
        assert self.test_fem.fem.parent.software_state == "Error"
        assert self.test_fem.fem.hardware_connected is True
        assert self.test_fem.fem.hardware_busy is False

    def test_prepare_farm_mode(self):
        """Test that function works okay."""
        self.test_fem.fem.load_farm_mode_json_parameters = Mock()
        self.test_fem.fem.verify_farm_mode_parameters = Mock()
        rc = self.test_fem.fem.prepare_farm_mode()
        self.test_fem.fem.load_farm_mode_json_parameters.assert_called()
        self.test_fem.fem.verify_farm_mode_parameters.assert_called()
        assert rc is True

    def test_prepare_farm_mode_handles_error(self):
        """Test that function handles bad json parameter(s)."""
        self.test_fem.fem.load_farm_mode_json_parameters = Mock(side_effect=HexitecFemError(""))
        self.test_fem.fem.farm_mode_prepared = True     # From an earlier, successful load
        rc = self.test_fem.fem.prepare_farm_mode()
        assert rc is False
        assert self.test_fem.fem.farm_mode_prepared is False

    def test_load_farm_mode_json_parameters_handles_file_not_found(self):
        """Test that function handles file not found Exception."""
        self.test_fem.fem.farm_mode_file = None
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.load_farm_mode_json_parameters()
        assert exc_info.type is HexitecFemError

    def test_load_farm_mode_json_parameters_handles_TypeError(self):
        """Test that function handles TypeError."""
        self.test_fem.fem.farm_mode_file = Mock()
        self.test_fem.fem.farm_mode_file.side_effect = TypeError
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.load_farm_mode_json_parameters()
        assert exc_info.type is HexitecFemError

    def test_verify_farm_mode_parameters(self):
        """Test that Farm mode parameters can be verified."""
        self.test_fem.fem.verify_farm_mode_parameters("lo")
        ip = '127.0.0.1'
        mac = '00:00:00:00:00:00'
        assert self.test_fem.fem.server_ctrl_ip == ip
        assert self.test_fem.fem.server_ctrl_mac == mac
        assert self.test_fem.fem.farm_mode_targets == 2

    def test_extract_interface_parameter_handles_exception(self):
        """Test that function handles Exception."""
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.extract_interface_parameters("invalid_iface")
        assert exc_info.type is HexitecFemError

    def test_extract_string_parameters_handles_exception(self):
        """Test that function handles Exception."""
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.extract_string_parameters(["list", "not_supported"])
        assert exc_info.type is HexitecFemError

    def test_nxct_triggering_farm_mode_config(self):
        """Test functiom works ok."""
        ip_addresses, macs, ports, frames_per_trigger = None, None, None, None
        self.test_fem.fem.nxct_untriggering_farm_mode_config = Mock()
        self.test_fem.fem.nxct_triggering_farm_mode_config(ip_addresses, macs, ports, frames_per_trigger)
        self.test_fem.fem.nxct_untriggering_farm_mode_config.assert_called_with(ip_addresses, macs, ports)

    def test_epac_triggering_farm_mode_config(self):
        """Test function works ok."""
        # Farm mode parameters
        ip_addresses = ['10.0.2.1', '10.0.1.1', '10.0.1.1', '10.0.2.1']
        macs = ['9c:69:b4:60:b8:26', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:26']
        ports = [61651, 61651, 61650, 61650]
        frames_per_trigger = 4
        # Expected farm mode settings
        ip_lut1 = ['10.0.2.1', '10.0.2.1', '10.0.2.1', '10.0.2.1']
        ip_lut2 = ['10.0.1.1', '10.0.1.1', '10.0.1.1', '10.0.1.1']
        mac_lut1 = ['9c:69:b4:60:b8:26', '9c:69:b4:60:b8:26', '9c:69:b4:60:b8:26', '9c:69:b4:60:b8:26']
        mac_lut2 = ['9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25']
        port_lut1 = [61651, 61651, 61650, 61650]
        port_lut2 = [61651, 61651, 61650, 61650]

        ip1, ip2, mac1, mac2, port1, port2 = \
            self.test_fem.fem.epac_triggering_farm_mode_config(ip_addresses, macs, ports, frames_per_trigger)
        assert ip1 == ip_lut1
        assert ip2 == ip_lut2
        assert mac1 == mac_lut1
        assert mac2 == mac_lut2
        assert port1 == port_lut1
        assert port2 == port_lut2

    def test_epac_untriggering_farm_mode_config(self):
        """Test function works ok."""
        ip_addresses = ['10.0.2.1', '10.0.1.1', '10.0.1.1', '10.0.2.1']
        macs = ['9c:69:b4:60:b8:26', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:26']
        ports = [61650, 61650, 61651, 61651]
        # Expected farm mode settings
        ip_lut1 = ['10.0.2.1']
        ip_lut2 = ['10.0.1.1']
        mac_lut1 = ['9c:69:b4:60:b8:26']
        mac_lut2 = ['9c:69:b4:60:b8:25']
        port_lut1 = [61650]
        port_lut2 = [61651]
        ip1, ip2, mac1, mac2, port1, port2 = \
            self.test_fem.fem.epac_untriggering_farm_mode_config(ip_addresses, macs, ports)
        assert ip1 == ip_lut1
        assert ip2 == ip_lut2
        assert mac1 == mac_lut1
        assert mac2 == mac_lut2
        assert port1 == port_lut1
        assert port2 == port_lut2

    def test_nxct_untriggering_farm_mode_config(self):
        """Test function works ok."""
        # Farm mode parameters
        ip_addresses = ['10.0.2.1', '10.0.1.1', '10.0.1.1', '10.0.2.1']
        macs = ['9c:69:b4:60:b8:26', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:25', '9c:69:b4:60:b8:26']
        ports = [61650, 61650, 61651, 61651]
        # Expected farm mode settings
        ip_lut1 = ['10.0.2.1', '10.0.1.1']
        ip_lut2 = ['10.0.1.1', '10.0.2.1']
        mac_lut1 = ['9c:69:b4:60:b8:26', '9c:69:b4:60:b8:25']
        mac_lut2 = ['9c:69:b4:60:b8:25', '9c:69:b4:60:b8:26']
        port_lut1 = [61650, 61651]
        port_lut2 = [61650, 61651]
        ip1, ip2, mac1, mac2, port1, port2 = \
            self.test_fem.fem.nxct_untriggering_farm_mode_config(ip_addresses, macs, ports)
        assert ip1 == ip_lut1
        assert ip2 == ip_lut2
        assert mac1 == mac_lut1
        assert mac2 == mac_lut2
        assert port1 == port_lut1
        assert port2 == port_lut2

    def test_populate_lists(self):
        """Test function works ok."""
        self.test_fem.fem.farm_target_ip = ['10.0.1.2', '10.0.1.3', '10.0.1.4', '10.0.1.1']
        ip_lut1 = ['10.0.1.2', '10.0.1.4']
        ip_lut2 = ['10.0.1.3', '10.0.1.1']
        self.test_fem.fem.farm_target_mac = ['5c:6f:69:f8:57:d0', '5c:6f:69:f8:a3:e0',
                                             '5c:6f:69:f8:7a:10']
        mac_lut1 = ['5c:6f:69:f8:57:d0', '5c:6f:69:f8:7a:10', '5c:6f:69:f8:a3:e0']
        mac_lut2 = ['5c:6f:69:f8:a3:e0', '5c:6f:69:f8:57:d0', '5c:6f:69:f8:7a:10']
        lut1, lut2 = self.test_fem.fem.populate_lists(self.test_fem.fem.farm_target_ip)
        assert lut1 == ip_lut1
        assert lut2 == ip_lut2
        lut1, lut2 = self.test_fem.fem.populate_lists(self.test_fem.fem.farm_target_mac)
        assert lut1 == mac_lut1
        assert lut2 == mac_lut2

    @patch('hexitec_vsr.VsrModule')
    def test_initialise_hardware_epac_triggered(self, mocked_vsr_module):
        """Test initialise_hardware for EPAC triggered mode when VSR enabling fails."""
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.hardware_connected = True
            self.test_fem.fem.hardware_busy = False
            self.test_fem.fem.check_hardware_ready = Mock()
            self.test_fem.fem.broadcast_VSRs = mocked_vsr_module
            self.test_fem.fem.broadcast_VSRs.enable_module = Mock(return_value=True)
            self.test_fem.fem.broadcast_VSRs._get_status = Mock()
            self.test_fem.fem.parent.operating_mode = "EPAC"
            self.test_fem.fem.triggering_mode = "triggered"
            # self.test_fem.fem.flag_error = Mock()

            self.test_fem.fem.initialise_hardware()
            i = mock_loop.instance()
            i.call_later.assert_called_with(10, self.test_fem.fem.setup_data_lane_1)

    def test_initialise_hardware_fails_if_not_connected(self):
        """Test function fails when no connection established."""
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.initialise_hardware()
        error = "Can't initialise hardware without a connection"
        assert exc_info.value.args[0] == error
        assert exc_info.type is ParameterTreeError
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_initialise_hardware_fails_unknown_exception(self):
        """Test function fails unexpected exception."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.setup_data_lane_1 = Mock()
        self.test_fem.fem.setup_data_lane_1.side_effect = AttributeError()
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.initialise_hardware()
        error = "Camera initialisation failed"
        assert self.test_fem.fem.status_error == error
        assert exc_info.value.args[0] == f"{error}: "
        assert exc_info.type is ParameterTreeError
        assert self.test_fem.fem.hardware_busy is False

    def test_initialise_hardware_fails_if_hardware_busy(self):
        """Test function fails when hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.initialise_hardware()
        error = "Can't initialise hardware, Hardware busy"
        assert exc_info.value.args[0] == error
        assert exc_info.type is ParameterTreeError

    @patch('hexitec_vsr.VsrModule')
    def test_initialise_hardware_epac_triggered_vsr_enable_fails(self, mocked_vsr_module):
        """Test initialise_hardware for EPAC triggered mode when VSR enabling fails."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.check_hardware_ready = Mock()
        self.test_fem.fem.broadcast_VSRs = mocked_vsr_module
        self.test_fem.fem.broadcast_VSRs.enable_module = Mock(return_value=False)
        self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value="hello?")
        self.test_fem.fem.parent.operating_mode = "EPAC"
        self.test_fem.fem.triggering_mode = "triggered"
        self.test_fem.fem.flag_error = Mock()

        self.test_fem.fem.initialise_hardware()
        self.test_fem.fem.flag_error.assert_called_once()
        call_args = self.test_fem.fem.flag_error.call_args
        assert "Not all VSR(s) enabled" in call_args[0]
        assert self.test_fem.fem.hardware_busy is False

    def test_power_up_modules(self):
        """Test function works."""
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.connect = Mock()
            # vsrs_selected = 0x3F
            # self.test_fem.fem.vsrs_selected = vsrs_selected
            # Test VSRs can all be enabled
            self.test_fem.fem.hardware_connected = False
            self.test_fem.fem.broadcast_VSRs.enable_module = Mock(return_value=True)
            status = "fake_status"
            self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value=status)

            # Test HVs can all be enabled
            self.test_fem.fem.broadcast_VSRs.hv_enable = Mock(return_value=True)
            status = "fake_status"
            self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value=status)

            self.test_fem.fem.power_up_modules()
            assert self.test_fem.fem.hardware_connected is True
            i = mock_loop.instance()
            i.call_later.assert_called_with(10, self.test_fem.fem.cam_connect_completed)

    def test_power_up_modules_flags_vsr_unpowered(self):
        """Test function works."""
        self.test_fem.fem.connect = Mock()
        # vsrs_selected = 0x3F
        # self.test_fem.fem.vsrs_selected = vsrs_selected
        # Test VSRs can all be enabled
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.broadcast_VSRs.enable_module = Mock(return_value=False)
        vsr_statuses = "fake_status"
        self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value=vsr_statuses)

        # # Test HVs can all be enabled
        # self.test_fem.fem.broadcast_VSRs.hv_enable = Mock(return_value=True)
        # status = "fake_status"
        # self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value=status)

        self.test_fem.fem.flag_error = Mock()
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem.power_up_modules()
        message = "Not all VSRs powered up"
        error = "{}".format(vsr_statuses)
        self.test_fem.fem.flag_error.assert_called_with(message, error)
        assert self.test_fem.fem.hardware_busy is False

    def test_power_up_modules_flags_hvs_unpowered(self):
        self.test_fem.fem.connect = Mock()
        # vsrs_selected = 0x3F
        # self.test_fem.fem.vsrs_selected = vsrs_selected
        # Test VSRs can all be enabled
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.broadcast_VSRs.enable_module = Mock(return_value=True)
        vsr_statuses = "fake_status"
        self.test_fem.fem.broadcast_VSRs._get_status = Mock(return_value=vsr_statuses)

        # Test HVs can all be enabled
        self.test_fem.fem.broadcast_VSRs.hv_enable = Mock(return_value=False)

        self.test_fem.fem.flag_error = Mock()
        self.test_fem.fem.hardware_busy = True
        self.test_fem.fem.power_up_modules()
        message = "VSRs' HV didn't turn on"
        error = "{}".format(vsr_statuses)
        self.test_fem.fem.flag_error.assert_called_with(message, error)
        assert self.test_fem.fem.hardware_busy is False

    def test_power_up_modules_flags_socket_error(self):
        """Test function will handle if not all of selected HVs are powered on."""
        self.test_fem.fem.data_path_reset = Mock()
        self.test_fem.fem.data_path_reset.side_effect = socket_error()
        self.test_fem.fem.flag_error = Mock()
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True

        error = "Power up modules Error"
        self.test_fem.fem.power_up_modules()
        self.test_fem.fem.flag_error.assert_called_with(error, "")
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hardware_busy is False

    def test_collect_data_fails_on_exception(self):
        """Test function can handle unexpected exception."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.acquire_data_prep = Mock()
        self.test_fem.fem.acquire_data_prep.side_effect = AttributeError()
        error = "Data acquisition failed"
        self.test_fem.fem.flag_error = Mock()
        self.test_fem.fem.collect_data()
        self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_collect_data_works(self):
        """Test function works all right."""
        # Ensure correct circumstances
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.hardware_busy = False
        # Reset variables, to be checked post run
        self.test_fem.fem.acquisition_completed = False
        self.test_fem.fem.acquire_data_prep = Mock()
        self.test_fem.fem.collect_data()
        assert self.test_fem.fem.hardware_busy is True
        self.test_fem.fem.acquire_data_prep.assert_called()

    def test_disconnect_hardware(self):
        """Test the function works ok."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hv_bias_enabled = True
        self.test_fem.fem.disconnect_hardware()
        assert self.test_fem.fem.hardware_connected is False
        assert self.test_fem.fem.hv_bias_enabled is False

    def test_disconnect_hardware_fails_without_connection(self):
        """Test function fails without established hardware connection."""
        self.test_fem.fem.hardware_connected = False
        self.test_fem.fem.disconnect_hardware()
        error = "Failed to disconnect: No connection to disconnect"
        assert self.test_fem.fem._get_status_error() == error

    def test_disconnect_hardware_handles_exception(self):
        """Test function can handle Exception thrown."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.cam_disconnect = Mock()
        self.test_fem.fem.cam_disconnect.side_effect = Exception("")
        self.test_fem.fem.disconnect_hardware()
        error = "Disconnection failed"
        assert self.test_fem.fem.status_error == error

    def test_accessor_functions(self):
        """Test access functions handle bools."""
        number_frames = 1001
        self.test_fem.fem.frame_rate = 0
        self.test_fem.fem.set_number_frames(number_frames)
        assert self.test_fem.fem.get_number_frames() == number_frames

        for bEnabled in True, False:
            self.test_fem.fem.set_debug(bEnabled)
            assert self.test_fem.fem.get_debug() == bEnabled

    def test_set_all_data_sent(self):
        """Test function works ok."""
        all_data_sent = 5
        self.test_fem.fem.set_all_data_sent(all_data_sent)
        self.test_fem.fem.all_data_sent == all_data_sent

    def set_all_data_sent(self, all_data_sent):
        """Set whether all data has been sent (hardware simulation)."""
        self.all_data_sent = all_data_sent

    def test_cam_connect_completed(self):
        """Test function works ok."""
        self.test_fem.fem.parent.daq.commit_configuration = Mock()
        self.test_fem.fem.cam_connect_completed()
        assert self.test_fem.fem.hardware_busy is False
        assert self.test_fem.fem.parent.software_state == "Idle"
        self.test_fem.fem.parent.daq.commit_configuration.assert_called()

    def test_cam_disconnect(self):
        """Test function works ok."""
        self.test_fem.fem.send_cmd = Mock()
        self.test_fem.fem.disconnect = Mock()
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.cam_disconnect()
        assert self.test_fem.fem.system_initialised is False

    def test_cam_disconnect_fails_network_error(self):
        """Test function handles socket error."""
        self.test_fem.fem.disconnect = Mock()
        self.test_fem.fem.disconnect.side_effect = socket_error()

        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.cam_disconnect()
        assert exc_info.type is HexitecFemError
        assert self.test_fem.fem.hardware_connected is False

    def test_cam_disconnect_fails_struct_error(self):
        """Test function handles struct error."""
        import struct
        self.test_fem.fem.disconnect = Mock()
        self.test_fem.fem.disconnect.side_effect = struct.error()
        self.test_fem.fem.parent.leak_fault_counter = 0

        with pytest.raises(struct.error) as exc_info:
            self.test_fem.fem.cam_disconnect()
        assert exc_info.type is struct.error
        assert self.test_fem.fem.hardware_connected is False
        self.test_fem.fem.parent.leak_fault_counter == 1

    def test_cam_disconnect_fails_attribute_error(self):
        """Test function handles attribute error."""
        self.test_fem.fem.disconnect = Mock()
        self.test_fem.fem.disconnect.side_effect = AttributeError()

        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.cam_disconnect()
        assert exc_info.type is HexitecFemError
        assert self.test_fem.fem.hardware_connected is False

    def test_acquire_data_prep_hardware_calls(self):
        """Nominally tests the four hardware functions called by acquire_data.

            Actually just bumps the unit test coverage to 100%.
            TODO Cover four functions directly:
            frame_reset_to_zero, data_path_reset, set_nof_frames, data_en
        """
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.acquire_data_prep()
            i = mock_loop.instance()
            i.call_later.assert_called_with(0.2, self.test_fem.fem.acquire_data_ready)

    def test_acquire_data_prep_untriggered_mode(self):
        """Test function handles normal configuration."""
        self.test_fem.fem.frame_reset_to_zero = Mock()
        self.test_fem.fem.data_path_reset = Mock()
        self.test_fem.fem.set_nof_frames = Mock()
        self.test_fem.fem.data_en = Mock()
        number_frames = 10
        self.test_fem.fem.number_frames = number_frames
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.acquire_data_prep()
            i = mock_loop.instance()
            i.call_later.assert_called_with(0.2, self.test_fem.fem.acquire_data_ready)
            self.test_fem.fem.frame_reset_to_zero.assert_called_once()
            self.test_fem.fem.data_path_reset.assert_called_once()
            self.test_fem.fem.set_nof_frames.assert_called_once_with(number_frames)
            self.test_fem.fem.data_en.assert_has_calls([call(enable=True)])
            self.assertEqual(self.test_fem.fem.data_en.call_count, 1)

    def test_acquire_data_prep_epac_triggered_mode(self):
        """Test function handles normal configuration."""
        self.test_fem.fem.frame_reset_to_zero = Mock()
        self.test_fem.fem.data_path_reset = Mock()
        self.test_fem.fem.set_nof_frames = Mock()
        self.test_fem.fem.data_en = Mock()
        self.test_fem.fem.set_bit = Mock()
        self.test_fem.fem.reset_bit = Mock()
        self.test_fem.fem.triggering_mode = "triggered"
        self.test_fem.fem.parent.operating_mode = "EPAC"
        with patch("RdmaUdp.rdma_register_helpers") as rdma_mock:
            rdma_mock.decode_field = Mock()
            rdma_mock.decode_field.return_value = 0x1
            with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
                self.test_fem.fem.acquire_data_prep()
                i = mock_loop.instance()
                i.call_later.assert_called_with(0.2, self.test_fem.fem.acquire_data_await_dummy_trigger_processed)
                self.test_fem.fem.frame_reset_to_zero.assert_called_once()
                self.test_fem.fem.data_path_reset.assert_called_once()
                self.test_fem.fem.set_bit.assert_called_with(HEX_REGISTERS.HEXITEC_2X6_HEXITEC_CTRL,
                                                             "HEXITEC_ACQ_TRIGGER_INIT")

    def test_acquire_data_prep_handles_exception(self):
        """Test function handles exception."""
        self.test_fem.fem.create_iso_timestamp = Mock()
        self.test_fem.fem.create_iso_timestamp.side_effect = Exception()
        self.test_fem.fem.flag_error = Mock()
        with patch("hexitec.HexitecFem.IOLoop"):
            with pytest.raises(ParameterTreeError) as exc_info:
                self.test_fem.fem.acquire_data_prep()
            error = "Failed to start acquire_data_prep"
            assert exc_info.value.args[0] == error
            assert self.test_fem.fem.hardware_busy is False
            self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_acquire_data_await_dummy_trigger_processed_finished(self):
        """Test function handles firmware processed dummy trigger."""
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [0x20000000]
        self.test_fem.fem.acquire_data_ready = Mock()
        with patch("hexitec.HexitecFem.IOLoop"):
            self.test_fem.fem.acquire_data_await_dummy_trigger_processed()
            self.test_fem.fem.acquire_data_ready.assert_called()

    @patch('hexitec_vsr.VsrModule')
    def test_acquire_data_await_dummy_trigger_processed_handles_socket_error(self, mocked_vsr_module):
        """Test function handles firmware processed dummy trigger."""
        # Suppress 7 pytest.PytestUnraisableExceptionWarning from vsr.hv_disable() call:
        mocked_vsr_module.hv_disable = Mock()
        self.test_fem.fem.broadcast_VSRs = mocked_vsr_module
        self.test_fem.fem.vsr_list = [mocked_vsr_module]
        with patch("hexitec.HexitecFem.RdmaUDP"):
            self.test_fem.fem.flag_error = Mock()

            error = "Awaiting dummy trigger processing Error"
            self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
            self.test_fem.fem.x10g_rdma.udp_rdma_read.side_effect = socket_error()
            self.test_fem.fem.acquire_data_ready = Mock()
            self.test_fem.fem.hardware_busy = True
            self.test_fem.fem.acquire_data_await_dummy_trigger_processed()
            self.test_fem.fem.flag_error.assert_called_with(error, "")
            assert self.test_fem.fem.hardware_busy is False
            assert self.test_fem.fem.hardware_connected is False
            # Fixture's VsrModule.__del__ reads via this mock at teardown; stop it raising
            self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock(return_value=[0])

    def test_acquire_data_await_dummy_trigger_processed_ongoing(self):
        """Test function handles firmware not yet processed dummy trigger."""
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [5]
        self.test_fem.fem.dummy_trigger_deadline = time.monotonic() + 10
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.acquire_data_await_dummy_trigger_processed()
            i = mock_loop.instance()
            i.call_later.assert_called_with(0.1, self.test_fem.fem.acquire_data_await_dummy_trigger_processed)

    def test_dummy_trigger_timeout_default_and_configurable(self):
        """Test dummy trigger timeout defaults to 5 s, overridable from fem config."""
        assert self.test_fem.fem.dummy_trigger_timeout == 5.0
        config = {"farm_mode": "/some/config.json", "dummy_trigger_timeout": "2.5"}
        with patch("hexitec.HexitecFem.RdmaUDP"):
            fem = HexitecFem(self.test_fem.detector, config)
        assert fem.dummy_trigger_timeout == 2.5

    def test_acquire_data_prep_sets_dummy_trigger_deadline(self):
        """Test EPAC triggered acquire_data_prep arms the dummy trigger deadline."""
        fem = self.test_fem.fem
        fem.frame_reset_to_zero = Mock()
        fem.data_path_reset = Mock()
        fem.set_nof_frames = Mock()
        fem.data_en = Mock()
        fem.set_bit = Mock()
        fem.reset_bit = Mock()
        fem.triggering_mode = "triggered"
        fem.parent.operating_mode = "EPAC"
        fem.dummy_trigger_timeout = 3.0
        with patch("hexitec.HexitecFem.IOLoop"):
            before = time.monotonic()
            fem.acquire_data_prep()
        assert before + 3.0 <= fem.dummy_trigger_deadline <= time.monotonic() + 3.0

    def test_acquire_data_await_dummy_trigger_processed_times_out(self):
        """Test a dummy trigger never processed flags error and clears busy (issue #100)."""
        fem = self.test_fem.fem
        fem.x10g_rdma.udp_rdma_read = Mock(return_value=[5])
        fem.dummy_trigger_deadline = time.monotonic() - 1
        fem.hardware_connected = True
        fem.hardware_busy = True
        fem.parent.daq.in_progress = True
        fem.flag_error = Mock()
        fem.data_en = Mock()
        fem.abort_data_acquisition = Mock()
        fem.acquire_data_ready = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            fem.acquire_data_await_dummy_trigger_processed()
            mock_loop.instance().call_later.assert_not_called()
        error = "Awaiting dummy trigger processing Error"
        fem.flag_error.assert_called_with(error, "Dummy trigger not processed within 5.0 s")
        fem.data_en.assert_called_with(enable=False)
        fem.abort_data_acquisition.assert_has_calls([call(enable=True), call(enable=False)])
        fem.acquire_data_ready.assert_not_called()
        assert fem.hardware_busy is False
        assert fem.parent.daq.in_progress is False
        assert fem.hardware_connected is True

    def test_acquire_data_await_dummy_trigger_processed_cancelled(self):
        """Test a cancelled acquisition stops polling and takes the cancel path."""
        fem = self.test_fem.fem
        fem.x10g_rdma.udp_rdma_read = Mock(return_value=[0])
        fem.cancel_acquisition = True
        fem.acquire_data_completed = Mock()
        fem.acquire_data_ready = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            fem.acquire_data_await_dummy_trigger_processed()
            mock_loop.instance().call_later.assert_not_called()
        fem.acquire_data_completed.assert_called_once()
        fem.x10g_rdma.udp_rdma_read.assert_not_called()
        fem.acquire_data_ready.assert_not_called()

    def test_acquire_data_await_dummy_trigger_processed_cancel_clears_busy(self):
        """Test the real cancel path clears hardware_busy while awaiting dummy trigger."""
        fem = self.test_fem.fem
        fem.cancel_acquisition = True
        fem.hardware_busy = True
        fem.abort_data_acquisition = Mock()
        fem.data_en = Mock()
        fem.data_path_reset = Mock()
        with patch("hexitec.HexitecFem.IOLoop"), patch.object(fem, "vsr_list", []):
            fem.acquire_data_await_dummy_trigger_processed()
        assert fem.hardware_busy is False
        assert fem.cancel_acquisition is False
        fem.data_en.assert_called_with(enable=False)

    def test_acquire_data_await_dummy_trigger_processed_handles_exception(self):
        """Test a non-socket exception flags error and clears busy."""
        fem = self.test_fem.fem
        fem.x10g_rdma.udp_rdma_read = Mock(side_effect=KeyError("bad"))
        fem.hardware_connected = True
        fem.dummy_trigger_deadline = time.monotonic() + 10
        fem.hardware_busy = True
        fem.parent.daq.in_progress = True
        fem.flag_error = Mock()
        fem.abort_data_acquisition = Mock(side_effect=socket_error("down"))
        with patch("hexitec.HexitecFem.IOLoop"):
            fem.acquire_data_await_dummy_trigger_processed()
        fem.flag_error.assert_called_with("Awaiting dummy trigger processing Error", "'bad'")
        assert fem.hardware_busy is False
        assert fem.parent.daq.in_progress is False
        assert fem.hardware_connected is True
        # Fixture's VsrModule.__del__ reads via this mock at teardown; stop it raising
        fem.x10g_rdma.udp_rdma_read = Mock(return_value=[0])

    def test_acquire_data_ready(self):
        """Test function handles normal configuration."""
        self.test_fem.fem.data_en = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.acquire_data_ready()
            i = mock_loop.instance()
            i.call_later.assert_called_with(0.1, self.test_fem.fem.check_acquire_finished)
            self.test_fem.fem.data_en.assert_has_calls([call(enable=False)])
            self.assertEqual(self.test_fem.fem.data_en.call_count, 1)
            assert self.test_fem.fem.parent.software_state == "Acquiring"

    def test_acquire_data_ready_handles_exception(self):
        """Test function handles exception."""
        self.test_fem.fem.data_en = Mock()
        self.test_fem.fem.data_en.side_effect = Exception()
        self.test_fem.fem.flag_error = Mock()
        with patch("hexitec.HexitecFem.IOLoop"):
            with pytest.raises(ParameterTreeError) as exc_info:
                self.test_fem.fem.acquire_data_ready()
            error = "Failed to start acquire_data_ready"
            assert exc_info.value.args[0] == error
            assert self.test_fem.fem.hardware_busy is False
            self.test_fem.fem.flag_error.assert_called_with(error, "")

    def test_check_acquire_finished_handles_cancel(self):
        """Test check_acquire_finished calls acquire_data_completed if acquire cancelled."""
        with patch("hexitec.HexitecFem.IOLoop"):
            with patch("logging.debug") as mock_log:
                self.test_fem.fem.cancel_acquisition = True
                self.test_fem.fem.acquire_data_completed = Mock()

                self.test_fem.fem.check_acquire_finished()
                self.test_fem.fem.acquire_data_completed.assert_called()
                mock_log.assert_called_with("Acquire cancellation initiated")

    def test_check_acquire_finished_handles_data_transmission_complete(self):
        """Test check_acquire_finished handles data transmited."""
        self.test_fem.fem.cancel_acquisition = False
        self.test_fem.fem.acquire_data_completed = Mock()
        self.test_fem.fem.check_acquire_finished()
        self.test_fem.fem.acquire_data_completed.assert_called()

    def test_check_acquire_finished_handles_data_transmission_ongoing(self):
        """Test check_acquire_finished handles ongoing data transmission."""
        self.test_fem.fem.cancel_acquisition = False
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [0]
        self.test_fem.fem.acquire_data_completed = Mock()
        with patch("hexitec.HexitecFem.IOLoop") as mock_loop:
            self.test_fem.fem.check_acquire_finished()
            i = mock_loop.instance()
            i.call_later.assert_called_with(0.1, self.test_fem.fem.check_acquire_finished)

    def test_check_acquire_finished_handles_HexitecFemError(self):
        """Test check_acquire_finished handles HexitecFemError exception."""
        self.test_fem.fem.cancel_acquisition = True
        self.test_fem.fem.acquisition_completed = False
        self.test_fem.fem.acquire_data_completed = Mock()
        e_msg = "Bad Error"
        self.test_fem.fem.acquire_data_completed.side_effect = HexitecFemError(e_msg)

        self.test_fem.fem.check_acquire_finished()
        error = "Failed to collect data: {}".format(e_msg)
        assert self.test_fem.fem._get_status_error() == error
        assert self.test_fem.fem.acquisition_completed is True

    def test_check_acquire_finished_handles_exception(self):
        """Test check_acquire_finished handles bog standard exception."""
        self.test_fem.fem.cancel_acquisition = True
        self.test_fem.fem.acquisition_completed = False
        self.test_fem.fem.acquire_data_completed = Mock()
        e_msg = "Badder Error"
        self.test_fem.fem.acquire_data_completed.side_effect = Exception(e_msg)

        self.test_fem.fem.check_acquire_finished()
        error = "Data acquisition failed: {}".format(e_msg)
        assert self.test_fem.fem._get_status_error() == error
        assert self.test_fem.fem.acquisition_completed is True

    def test_acquire_data_completed_handles_manual_stop(self):
        """Test function handles user stopping acquisition."""
        self.test_fem.fem.cancel_acquisition = True
        self.test_fem.fem.send_cmd = Mock()

        self.test_fem.fem.acquire_data_completed()

        assert self.test_fem.fem.cancel_acquisition is False
        assert self.test_fem.fem.hardware_busy is False
        assert self.test_fem.fem.acquisition_completed is True

    def test_acquire_data_completed(self):
        """Test function handles normal end of acquisition."""
        # Simulate dummy trigger already processed at start of run
        self.test_fem.fem.acquire_start_time = datetime.now(timezone.utc).astimezone().isoformat()
        self.test_fem.fem.parent.software_state = "Cold"
        self.test_fem.fem.acquire_data_completed()
        assert self.test_fem.fem.hardware_busy is False
        assert self.test_fem.fem.acquisition_completed is True
        assert self.test_fem.fem.all_data_sent == 0

    def test_run_collect_offsets(self):
        """Test function working okay."""
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.collect_offsets = Mock()
        self.test_fem.fem.run_collect_offsets()
        self.test_fem.fem.collect_offsets.assert_called()

    def test_run_collect_offsets_handles_hardware_disconnected(self):
        self.test_fem.fem.hardware_connected = False
        error = "Can't collect offsets without a connection"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.run_collect_offsets()
        assert exc_info.value.args[0] == error

    def test_run_collect_offsets_handles_hardware_busy(self):
        """Test function handles hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        error = "Can't collect offsets, Hardware busy"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.run_collect_offsets()
        assert exc_info.value.args[0] == error

    def test_run_collect_offsets_handles_system_not_initialised(self):
        """Test function handles system not yet initialised."""
        self.test_fem.fem.system_initialised = False
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.flag_error = Mock()
        error = "Can't collect offsets, system not initialised"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.run_collect_offsets()
        assert exc_info.value.args[0] == error
        self.test_fem.fem.flag_error.assert_called_with(error, "")

    @async_test
    async def test_collect_offsets(self):
        """Test function working okay."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.parent.software_state = "Idle"
        self.test_fem.fem.stop_sm = Mock()
        self.test_fem.fem.set_dc_controls = Mock()
        self.test_fem.fem.start_sm = Mock()
        self.test_fem.fem.await_dc_captured = Mock()
        self.test_fem.fem.clr_dc_controls = Mock()
        await self.test_fem.fem.collect_offsets()
        assert self.test_fem.fem.hardware_busy is False
        # State should revert back to previous state on completion
        assert self.test_fem.fem.parent.software_state == "Idle"

    @async_test
    async def test_collect_offsets_handles_exception(self):
        """Test function handles exception."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = False
        self.test_fem.fem.stop_sm = Mock()
        self.test_fem.fem.stop_sm.side_effect = AttributeError()
        await self.test_fem.fem.collect_offsets()
        error = "Failed to collect offsets"
        assert self.test_fem.fem.status_error == error

    @patch('hexitec_vsr.VsrModule')
    def test_stop_sm(self, mocked_vsr_module):
        """Test function working okay."""
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.stop_sm()
        self.test_fem.fem.vsr_list[0].disable_sm.assert_called()

    @patch('hexitec_vsr.VsrModule')
    def test_set_dc_controls(self, mocked_vsr_module):
        """Test function working okay."""
        vsr_list = [mocked_vsr_module]
        capt_avg_pict, spectroscopic_mode_en = True, True
        vcal_enabled = self.test_fem.fem.vcal_enabled
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.set_dc_controls(capt_avg_pict, spectroscopic_mode_en)
        self.test_fem.fem.vsr_list[0].set_dc_control_bits.assert_called_with(capt_avg_pict,
                                                                             vcal_enabled,
                                                                             spectroscopic_mode_en)

    @patch('hexitec_vsr.VsrModule')
    def test_clr_dc_controls(self, mocked_vsr_module):
        """Test function working okay."""
        vsr_list = [mocked_vsr_module]
        capt_avg_pict, spectroscopic_mode_en = True, True
        vcal_enabled = self.test_fem.fem.vcal_enabled
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.clr_dc_controls(capt_avg_pict, spectroscopic_mode_en)
        self.test_fem.fem.vsr_list[0].clr_dc_control_bits.assert_called_with(capt_avg_pict,
                                                                             vcal_enabled,
                                                                             spectroscopic_mode_en)

    @patch('hexitec_vsr.VsrModule')
    def test_start_sm(self, mocked_vsr_module):
        """Test function working okay."""
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.start_sm()
        self.test_fem.fem.vsr_list[0].enable_sm.assert_called()

    def test_await_dc_captured(self):
        """Test function working okay."""
        self.test_fem.fem.check_dc_statuses = Mock()
        self.test_fem.fem.check_dc_statuses.return_value = [7, 7, 7, 7, 7, 7]
        self.test_fem.fem.await_dc_captured()

    # Tox/GitHub Actions started failing, pytest: Fine
    def test_await_dc_captured_handles_timeout(self):
        """Test function working okay."""
        dc_statuses = [6, 6, 6, 6, 6, 6]
        self.test_fem.fem.check_dc_statuses = Mock()
        self.test_fem.fem.check_dc_statuses.return_value = dc_statuses

        e = "Dark images timed out. R.89: {}".format(dc_statuses)
        with patch("time.time") as mock_time:
            mock_time.side_effect = [0, 3]
            with pytest.raises(HexitecFemError) as exc_info:
                self.test_fem.fem.await_dc_captured()
            assert exc_info.type is HexitecFemError
            assert exc_info.value.args[0] == "%s" % e

    @patch('hexitec_vsr.VsrModule')
    def test_check_dc_statuses(self, mocked_vsr_module):
        """Test function working okay."""
        mocked_vsr_module.read_pll_status.return_value = 7
        mocked_vsr_module.enable_vcal = Mock()
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        replies = self.test_fem.fem.check_dc_statuses()
        assert replies == [7]

    def test_are_dc_ready_handles_all_ready(self):
        """Test function handle VSRs all return ready."""
        dc_statuses = [7, 7, 7, 7, 7, 7]
        all_dc_ready = self.test_fem.fem.are_dc_ready(dc_statuses)
        assert all_dc_ready is True

    def test_are_dc_ready_handles_not_all_ready(self):
        """Test function handle VSRs not all return ready."""
        dc_statuses = [7, 7, 6, 7, 7, 7]
        all_dc_ready = self.test_fem.fem.are_dc_ready(dc_statuses)
        assert all_dc_ready is False

    @patch('hexitec_vsr.VsrModule')
    def test_load_pwr_cal_read_enables_fails_unknown_vsr(self, mocked_vsr_module):
        """Test function handles unknown VSR address."""
        mocked_vsr_module.addr = 25
        # self.test_fem.fem.vsr_addr = mocked_vsr_module
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.load_pwr_cal_read_enables(mocked_vsr_module)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == "Unknown VSR address! (%s)" % mocked_vsr_module.addr

    @patch('hexitec_vsr.VsrModule')
    def test_load_pwr_cal_read_enables_default_enables(self, mocked_vsr_module):
        """Test function handles setting default values."""
        mocked_vsr_module.addr = 0x90
        self.test_fem.fem.load_pwr_cal_read_enables(mocked_vsr_module)
        enables_defaults = [0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30]
        mocked_vsr_module.set_column_calibration_mask.assert_called_with(enables_defaults, asic=2)
        mocked_vsr_module.set_row_calibration_mask.assert_called_with(enables_defaults, asic=2)

    @patch('hexitec_vsr.VsrModule')
    def test_load_pwr_cal_read_enables_custom_enables(self, mocked_vsr_module):
        """Test function handles setting customised values."""
        mocked_vsr_module.addr = 0x90
        self.test_fem.fem._extract_80_bits = Mock()
        enables = [0x30, 0x31, 0x32, 0x33, 0x35, 0x36, 0x37, 0x38, 0x39, 0x41]
        self.test_fem.fem._extract_80_bits.return_value = enables
        self.test_fem.fem.load_pwr_cal_read_enables(mocked_vsr_module)
        mocked_vsr_module.set_column_calibration_mask.assert_called_with(enables, asic=2)
        mocked_vsr_module.set_row_calibration_mask.assert_called_with(enables, asic=2)

    @patch('hexitec_vsr.VsrModule')
    def test_write_dac_values(self, mocked_vsr_module):
        """Test function handles writing dac values ok."""
        self.test_fem.fem.umid_value = 1
        self.test_fem.fem.vcal_value = 1
        self.test_fem.fem.write_dac_values(mocked_vsr_module.addr)

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system(self, mocked_vsr_module):
        """Test function initialises the system ok."""
        self.test_fem.fem.initialise_vsr = Mock()
        mocked_vsr_module.read_pll_status.return_value = 7
        mocked_vsr_module.enable_vcal = Mock()
        mocked_vsr_module.addr = 0x90
        mocked_vsr_module.slot = 1
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list

        self.test_fem.fem.x10g_rdma.udp_rdma_write = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [255]
        self.test_fem.fem.configure_unconfigured_fps = Mock()
        await self.test_fem.fem.initialise_system()
        assert self.test_fem.fem.parent.software_state == "Ready"
        # A FP restarted since Connect gets its configuration back
        self.test_fem.fem.configure_unconfigured_fps.assert_called_once()

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system_handles_pll_timeout(self, mocked_vsr_module):
        """Test function handles if PLL doesn't lock."""
        self.test_fem.fem.initialise_vsr = Mock()
        mocked_vsr_module.read_pll_status.return_value = 6
        mocked_vsr_module.enable_vcal = Mock()
        mocked_vsr_module.addr = 0x90
        mocked_vsr_module.slot = 1
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list

        self.test_fem.fem.x10g_rdma.udp_rdma_write = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [255]
        with patch("time.time") as mock_time:
            mock_time.side_effect = [0, 3]
            with patch("logging.error") as mock_log:
                await self.test_fem.fem.initialise_system()
                mock_log.assert_called()

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system_flags_unsynced_vsr(self, mocked_vsr_module):
        """Test function handles an unsynced vsr."""
        self.test_fem.fem.initialise_vsr = Mock()
        mocked_vsr_module.read_pll_status.return_value = 7
        mocked_vsr_module.enable_vcal = Mock()
        mocked_vsr_module.addr = 0x90
        mocked_vsr_module.slot = 1
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.x10g_rdma.write = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read = Mock()
        self.test_fem.fem.x10g_rdma.udp_rdma_read.return_value = [0xF0]

        with patch("logging.error") as mock_log:
            await self.test_fem.fem.initialise_system()
            mock_log.assert_called_with('VSR1 Error: Incomplete lock (0xF0)')

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system_handles_HexitecFemError(self, mocked_vsr_module):
        """Test function handles HexitecFemError."""
        mocked_vsr_module.stop_trigger_sm = Mock()
        mocked_vsr_module.stop_trigger_sm.side_effect = HexitecFemError("E")
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        await self.test_fem.fem.initialise_system()
        assert self.test_fem.fem.status_error == "Failed to initialise camera: {}".format("E")
        assert self.test_fem.fem.parent.software_state == "Error"

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system_handles_OSError(self, mocked_vsr_module):
        """Test function handles OSError."""
        mocked_vsr_module.stop_trigger_sm = Mock()
        mocked_vsr_module.stop_trigger_sm.side_effect = OSError("E")
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        await self.test_fem.fem.initialise_system()
        assert self.test_fem.fem.status_error == "Detector initialisation failed: {}".format("E")
        assert self.test_fem.fem.parent.software_state == "Error"

    @patch('hexitec_vsr.VsrModule')
    @async_test
    async def test_initialise_system_handles_Exception(self, mocked_vsr_module):
        """Test function handles Exception."""
        mocked_vsr_module.stop_trigger_sm = Mock()
        mocked_vsr_module.stop_trigger_sm.side_effect = Exception("E")
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        await self.test_fem.fem.initialise_system()
        assert self.test_fem.fem.status_error == "Camera initialisation failed: {}".format("E")
        assert self.test_fem.fem.parent.software_state == "Error"

    @patch("hexitec.HexitecFem.HexitecFem.load_pwr_cal_read_enables")
    @patch("hexitec.HexitecFem.HexitecFem.write_dac_values")
    def test_initialise_vsr(self, mock_write_dac_values, mock_load_pwr_cal_read_enables):
        vsr = MagicMock()
        row_s1 = 1
        s1_sph = 2
        sph_s2 = 3
        adc1_delay = 4
        delay_sync_signals = 5
        vcal2_vcal1 = 6
        self.test_fem.fem.row_s1 = row_s1
        self.test_fem.fem.s1_sph = s1_sph
        self.test_fem.fem.sph_s2 = sph_s2
        self.test_fem.fem.gain_string = "high"
        self.test_fem.fem.adc1_delay = adc1_delay
        self.test_fem.fem.delay_sync_signals = delay_sync_signals
        self.test_fem.fem.vcal2_vcal1 = vcal2_vcal1

        self.test_fem.fem.initialise_vsr(vsr)

        vsr.set_rows1_clock.assert_called_once_with(row_s1)
        vsr.set_s1sph.assert_called_once_with(s1_sph)
        vsr.set_sphs2.assert_called_once_with(sph_s2)
        vsr.set_gain.assert_called_once_with("high")
        vsr.set_adc_clock_delay.assert_called_once_with(adc1_delay)
        vsr.set_adc_signal_delay.assert_called_once_with(delay_sync_signals)
        vsr.set_sm_vcal_clock.assert_called_once_with(vcal2_vcal1)
        mock_load_pwr_cal_read_enables.assert_called_once_with(vsr)
        mock_write_dac_values.assert_called_once_with(vsr)
        vsr.initialise.assert_called_once()

    @patch("hexitec.HexitecFem.HexitecFem.load_pwr_cal_read_enables")
    @patch("hexitec.HexitecFem.HexitecFem.write_dac_values")
    def test_initialise_vsr_no_adc_delay(self, mock_write_dac_values,
                                         mock_load_pwr_cal_read_enables):
        vsr = MagicMock()
        row_s1 = 1
        s1_sph = 2
        sph_s2 = 3
        adc1_delay = -1
        self.test_fem.fem.row_s1 = row_s1
        self.test_fem.fem.s1_sph = s1_sph
        self.test_fem.fem.sph_s2 = sph_s2
        self.test_fem.fem.gain_string = "high"
        self.test_fem.fem.adc1_delay = adc1_delay
        self.test_fem.fem.delay_sync_signals = -1
        self.test_fem.fem.vcal2_vcal1 = -1

        self.test_fem.fem.initialise_vsr(vsr)

        vsr.set_rows1_clock.assert_called_once_with(row_s1)
        vsr.set_s1sph.assert_called_once_with(s1_sph)
        vsr.set_sphs2.assert_called_once_with(sph_s2)
        vsr.set_gain.assert_called_once_with("high")
        vsr.set_adc_clock_delay.assert_not_called()
        vsr.set_adc_signal_delay.assert_not_called()
        vsr.set_sm_vcal_clock.assert_not_called()
        mock_load_pwr_cal_read_enables.assert_called_once_with(vsr)
        mock_write_dac_values.assert_called_once_with(vsr)
        vsr.initialise.assert_called_once()

    @patch('hexitec_vsr.VsrModule')
    def test_configure_hardware_triggering_triggered_mode(self, mocked_vsr_module):
        """Test function working okay."""
        mocked_vsr_module.set_trigger_mode_number_frames = Mock()
        mocked_vsr_module.write_trigger_mode_number_frames = Mock()
        mocked_vsr_module.enable_trigger_mode_trigger_two_and_three = Mock()
        mocked_vsr_module.enable_trigger_input_two_and_three = Mock()
        mocked_vsr_module.start_trigger_sm = Mock()
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.triggering_frames = 15
        self.test_fem.fem.enable_trigger_mode = True
        self.test_fem.fem.enable_trigger_input = True
        self.test_fem.fem.start_trigger = True

        self.test_fem.fem.configure_hardware_triggering()
        self.test_fem.fem.vsr_list[0].set_trigger_mode_number_frames.assert_called_with(15)
        self.test_fem.fem.vsr_list[0].write_trigger_mode_number_frames.assert_called()
        self.test_fem.fem.vsr_list[0].enable_trigger_mode_trigger_two_and_three.assert_called()
        self.test_fem.fem.vsr_list[0].enable_trigger_input_two_and_three.assert_called()
        self.test_fem.fem.vsr_list[0].start_trigger_sm.assert_called()

    @patch('hexitec_vsr.VsrModule')
    def test_configure_hardware_triggering_all_enabled_no_mode(self, mocked_vsr_module):
        """Test function working okay."""
        mocked_vsr_module.set_trigger_mode_number_frames = Mock()
        mocked_vsr_module.write_trigger_mode_number_frames = Mock()
        mocked_vsr_module.disable_trigger_mode_trigger_two_and_three = Mock()
        mocked_vsr_module.disable_trigger_input_two_and_three = Mock()
        mocked_vsr_module.stop_trigger_sm = Mock()
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.triggering_frames = 8
        self.test_fem.fem.enable_trigger_mode = False
        self.test_fem.fem.enable_trigger_input = False
        self.test_fem.fem.start_trigger = False

        self.test_fem.fem.configure_hardware_triggering()
        self.test_fem.fem.vsr_list[0].set_trigger_mode_number_frames.assert_called_with(8)
        self.test_fem.fem.vsr_list[0].write_trigger_mode_number_frames.assert_called()
        self.test_fem.fem.vsr_list[0].disable_trigger_mode_trigger_two_and_three.assert_called()
        self.test_fem.fem.vsr_list[0].disable_trigger_input_two_and_three.assert_called()
        self.test_fem.fem.vsr_list[0].stop_trigger_sm.assert_called()

    @patch('hexitec_vsr.VsrModule')
    def test_configure_hardware_triggering_handles_Exception(self, mocked_vsr_module):
        """Test function working okay."""
        mocked_vsr_module.set_trigger_mode_number_frames = Mock()
        mocked_vsr_module.set_trigger_mode_number_frames.side_effect = Exception("Test Exception")
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.flag_error = Mock()

        self.test_fem.fem.configure_hardware_triggering()
        error = "Configure hardware triggering Error"
        self.test_fem.fem.flag_error(error)

    def test_calculate_frame_rate(self):
        """Test calculate_frame_rate works."""
        row_s1 = 5
        s1_sph = 1
        sph_s2 = 5
        self.test_fem.fem.row_s1 = row_s1
        self.test_fem.fem.s1_sph = s1_sph
        self.test_fem.fem.sph_s2 = sph_s2
        self.test_fem.fem.duration_enable = True
        self.test_fem.fem.calculate_frame_rate()
        duration = 2
        self.test_fem.fem.frame_rate = 0
        self.test_fem.fem.set_duration(duration)
        assert self.test_fem.fem.frame_rate == 7154.079227920547
        assert self.test_fem.fem.number_frames == 14308

    # TODO: Mock vsr.get_power_sensors() returning values
    @patch('hexitec_vsr.VsrModule')
    def test_read_pwr_voltages(self, mocked_vsr_module):
        """Test function working OK."""
        mocked_vsr_module.addr = 0x90
        self.test_fem.fem.read_pwr_voltages(mocked_vsr_module)

    @patch('hexitec_vsr.VsrModule')
    def test_read_pwr_voltages_bad_vsr(self, mocked_vsr_module):
        """Test function handles unexpected vsr."""
        mocked_vsr_module.addr = 151
        e = "HV: Invalid VSR address(0x{0:02X})".format(mocked_vsr_module.addr)
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.read_pwr_voltages(mocked_vsr_module)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == e

    # TODO: Mock vsr._get_env_sensors() returning values
    @patch('hexitec_vsr.VsrModule')
    def test_read_temperatures_humidity_values(self, mocked_vsr_module):
        """Test function work OK."""
        mocked_vsr_module.addr = 0x90
        self.test_fem.fem.read_temperatures_humidity_values(mocked_vsr_module)

    @patch('hexitec_vsr.VsrModule')
    def test_read_temperatures_humidity_values_handles_bad_vsr(self, mocked_vsr_module):
        """Test function handle misconfigured VSR."""
        mocked_vsr_module.addr = 151
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem.read_temperatures_humidity_values(mocked_vsr_module)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == \
            "Sensors: Invalid VSR address(0x{0:02X})".format(mocked_vsr_module.addr)
    """
    read_pwr_voltages(146) (2) value: -2.618273186812985
    read_temperatures_humidity_values(147) (3) value:
        ('31.089', '30.834', '27.81', '27.88', '33.94')
    read_pwr_voltages(147) (3) value: -4.079540219780256
    read_temperatures_humidity_values(148) (4) value:
        ('32.344', '30.185', '27.5', '28.5', '35.38')
    """

    def test_set_hexitec_config(self):
        """Test function handles configuration file ok."""
        filename = "hexitec_test_config.ini"
        self.test_fem.fem.set_hexitec_config(filename)

        assert self.test_fem.fem.row_s1 == 25
        assert self.test_fem.fem.s1_sph == 13
        assert self.test_fem.fem.sph_s2 == 57
        assert self.test_fem.fem.bias_level == 15
        assert self.test_fem.fem.vsrs_selected == 63

    def test_set_hexitec_config_vcal_off_gain_low(self):
        """Test function handles configuration file ok."""
        filename = "hexitec_test_config2.ini"
        self.test_fem.fem.set_hexitec_config(filename)

        assert self.test_fem.fem.row_s1 == 25
        assert self.test_fem.fem.s1_sph == 13
        assert self.test_fem.fem.sph_s2 == 57
        assert self.test_fem.fem.bias_level == 15
        assert self.test_fem.fem.vsrs_selected == 63

    @patch("builtins.open", new_callable=mock_open)
    def test_set_hexitec_config_fails_invalid_filename(self, mock_open):
        mock_open.side_effect = IOError
        rc = self.test_fem.fem.set_hexitec_config("invalid/file.name")
        error = "Cannot open provided hexitec file"
        assert self.test_fem.fem.status_error == error
        assert rc is None

    def test_set_hexitec_config_fails_missing_key(self):
        """Test function fails if filename misses a key."""
        filename = "hexitec_test_config.ini"
        error = "INI File Key Error: artificial error"
        self.test_fem.fem._extract_integer = Mock()
        self.test_fem.fem._extract_integer.side_effect = HexitecFemError(error[20:])
        self.test_fem.fem.set_hexitec_config(filename)
        assert self.test_fem.fem.status_error == error

    def test_set_start_trigger(self):
        """Test function sets start trigger ok."""
        self.test_fem.fem.start_trigger = False
        self.test_fem.fem.set_start_trigger(True)
        assert self.test_fem.fem.start_trigger is True

    def test_set_enable_trigger_mode(self):
        """Test function sets enable trigger mode ok."""
        self.test_fem.fem.enable_trigger_mode = False
        self.test_fem.fem.set_enable_trigger_mode(True)
        assert self.test_fem.fem.enable_trigger_mode is True

    def test_set_enable_trigger_input(self):
        """Test function sets enable trigger input ok."""
        self.test_fem.fem.enable_trigger_input = False
        self.test_fem.fem.set_enable_trigger_input(True)
        assert self.test_fem.fem.enable_trigger_input is True

    def test_set_triggering_mode_triggered_selected(self):
        """Test function sets triggering mode ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.triggering_mode = "none"
        self.test_fem.fem.set_triggering_mode("triggered")

        self.test_fem.fem.parent.daq.check_daq_acquiring_data.assert_called_with("trigger mode")
        assert self.test_fem.fem.triggering_mode == "triggered"
        assert self.test_fem.fem.enable_trigger_input is True
        assert self.test_fem.fem.enable_trigger_mode is True
        assert self.test_fem.fem.system_initialised is False

    def test_set_triggering_mode_none_selected(self):
        """Test function sets triggering mode ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.triggering_mode = "triggered"
        self.test_fem.fem.set_triggering_mode("none")

        self.test_fem.fem.parent.daq.check_daq_acquiring_data.assert_called_with("trigger mode")
        assert self.test_fem.fem.triggering_mode == "none"
        assert self.test_fem.fem.parent.daq.stacked_plugin_selected is False
        assert self.test_fem.fem.parent.daq.selected_dataset == "processed_frames"
        assert self.test_fem.fem.enable_trigger_input is False
        assert self.test_fem.fem.enable_trigger_mode is False
        assert self.test_fem.fem.system_initialised is False

    def test_set_triggering_mode_triggered_selected_epac(self):
        """Test function sets triggering mode ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.parent.operating_mode = "EPAC"
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.triggering_mode = "none"
        self.test_fem.fem.set_triggering_mode("triggered")

        self.test_fem.fem.parent.daq.check_daq_acquiring_data.assert_called_with("trigger mode")
        assert self.test_fem.fem.triggering_mode == "triggered"
        assert self.test_fem.fem.parent.daq.stacked_plugin_selected is True
        assert self.test_fem.fem.parent.daq.selected_dataset == "stacked_frames"
        assert self.test_fem.fem.enable_trigger_input is True
        assert self.test_fem.fem.enable_trigger_mode is True
        assert self.test_fem.fem.system_initialised is False

    def test_set_triggering_mode_handles_undefined_mode(self):
        """Test function sets triggering mode ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.triggering_mode = "none"
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.set_triggering_mode("made_up")
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Must be one of: triggered or none"
        assert self.test_fem.fem.system_initialised is True

    def test_set_triggering_frames(self):
        """Test function sets triggering frames ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.triggering_frames = 0

        self.test_fem.fem.set_triggering_frames(10)
        self.test_fem.fem.parent.daq.check_daq_acquiring_data.assert_called_with("trigger frames")
        assert self.test_fem.fem.triggering_frames == 10

    def test_set_triggering_frames_handles_wrong_type(self):
        """Test function sets triggering frames ok."""
        self.test_fem.fem.parent.daq.check_daq_acquiring_data = Mock()
        self.test_fem.fem.system_initialised = True
        self.test_fem.fem.triggering_frames = 0
        wrong_type = "Hello?"

        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.set_triggering_frames(wrong_type)
        self.test_fem.fem.parent.daq.check_daq_acquiring_data.assert_called_with("trigger frames")
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Not an integer!"
        assert self.test_fem.fem.system_initialised is True

    def test_extract_exponential(self):
        """Test function works ok."""
        hexitec_parameters = {'Control-Settings/Uref_mid': '1,000000E+3'}
        umid = self.test_fem.fem._extract_exponential(hexitec_parameters,
                                                      'Control-Settings/Uref_mid', bit_range=12)
        assert umid == 1366

    def test_extract_exponential_fails_out_of_range_value(self):
        """Test function fails on value outside of valid range of values."""
        hexitec_parameters = {'Control-Settings/Uref_mid': '4,097000E+3'}
        umid = self.test_fem.fem._extract_exponential(hexitec_parameters,
                                                      'Control-Settings/Uref_mid', bit_range=12)
        assert umid == -1

    def test_extract_exponential_fails_missing_key(self):
        """Test function fails on missing key (i.e. setting)."""
        hexitec_parameters = {'Control-Settings/U___ref_mid': '1,000000E+3'}
        key = 'Control-Settings/Uref_mid'
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem._extract_exponential(hexitec_parameters, key, bit_range=1)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == "ERROR: No '%s' Key defined!" % key

    def test_extract_float(self):
        """Test function works ok."""
        hexitec_parameters = {'Control-Settings/VCAL': '0.1'}
        vcal_value = self.test_fem.fem._extract_float(hexitec_parameters, 'Control-Settings/VCAL')
        assert vcal_value == 136

    def test_extract_float_fails_out_of_range_value(self):
        """Test function fails on value outside of valid range of values."""
        hexitec_parameters = {'Control-Settings/VCAL': '3.1'}
        vcal_value = self.test_fem.fem._extract_float(hexitec_parameters, 'Control-Settings/VCAL')
        assert vcal_value == -1

    def test_extract_float_fails_missing_key(self):
        """Test function fails on missing key (i.e. setting)."""
        hexitec_parameters = {'Control-Settings/___L': '1.3'}
        key = 'Control-Settings/VCAL'
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem._extract_float(hexitec_parameters, key)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == "Missing Key: '%s'" % key

    def test_extract_integer_fails_out_of_range_value(self):
        """Test fails on value outside of valid range."""
        hexitec_parameters = {'Control-Settings/ADC1 Delay': '-1'}
        delay = self.test_fem.fem._extract_integer(hexitec_parameters,
                                                   'Control-Settings/ADC1 Delay',
                                                   bit_range=2)
        assert delay == -1

    def test_extract_integer_fails_missing_key(self):
        """Test function fails on missing key (i.e. setting)."""
        hexitec_parameters = {'Control-Settings/nonsense': '1.3'}
        key = 'Control-Settings/ADC1 Delay'
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem._extract_integer(hexitec_parameters, key, bit_range=2)
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == "Missing Key: '%s'" % key

    def test_extract_boolean(self):
        """Test function works ok."""
        hexitec_parameters = {'my_bool': 'True'}
        my_bool = self.test_fem.fem._extract_boolean(hexitec_parameters, 'my_bool')
        assert my_bool is True
        hexitec_parameters = {'my_bool': 'False'}
        my_bool = self.test_fem.fem._extract_boolean(hexitec_parameters, 'my_bool')
        assert my_bool is False

    def test_extract_boolean_fails_invalid_value(self):
        """Test function fails non-Boolean value."""
        hexitec_parameters = {'Fake/Some_Bool': '_x?'}
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem._extract_boolean(hexitec_parameters, 'Fake/Some_Bool')
        assert exc_info.type is HexitecFemError

    def test_extract_boolean_fails_keyerror(self):
        """Test function fails KeyError."""
        hexitec_parameters = {'Fake/Some_Bool': '_x?'}
        with pytest.raises(HexitecFemError) as exc_info:
            self.test_fem.fem._extract_boolean(hexitec_parameters, 'Fake/No_Bool')
        assert exc_info.type is HexitecFemError

    def test_extract_80_bits(self):
        """Test function correctly extracts 80 bits from 4 channels."""
        vsr = 1
        all_80b = [255, 255, 255, 255, 255, 255, 255, 255, 255, 255]

        self.test_fem.fem.hexitec_parameters = \
            {'Sensor-Config_V1_S1/ColumnEn_1stChannel': '11111111111111111111',
             'Sensor-Config_V1_S1/ColumnEn_2ndChannel': '11111111111111111111',
             'Sensor-Config_V1_S1/ColumnEn_3rdChannel': '11111111111111111111',
             'Sensor-Config_V1_S1/ColumnEn_4thChannel': '11111111111111111111'}

        channel1 = self.test_fem.fem._extract_80_bits("ColumnEn_", vsr, 1, "Channel")
        assert channel1 == all_80b

    def test_extract_80_bits_missing_configuration(self):
        """Test function fails if any of the four channels not configured."""
        vsr = 1

        channel1 = self.test_fem.fem._extract_80_bits("ColumnEn_", vsr, 1, "Channel")
        assert channel1 == [-1]

        self.test_fem.fem.hexitec_parameters['Sensor-Config_V1_S1/ColumnEn_1stChannel'] = \
            '11111111111111111111'

        channel2 = self.test_fem.fem._extract_80_bits("ColumnEn_", vsr, 1, "Channel")
        assert channel2 == [-1]

        self.test_fem.fem.hexitec_parameters['Sensor-Config_V1_S1/ColumnEn_2ndChannel'] = \
            '11111111111111111111'

        channel3 = self.test_fem.fem._extract_80_bits("ColumnEn_", vsr, 1, "Channel")
        assert channel3 == [-1]

        self.test_fem.fem.hexitec_parameters['Sensor-Config_V1_S1/ColumnEn_3rdChannel'] = \
            '11111111111111111111'

        channel4 = self.test_fem.fem._extract_80_bits("ColumnEn_", vsr, 1, "Channel")
        assert channel4 == [-1]

    def test_extract_channel_data_fails_wrong_value_length(self):
        """Test function fails if provided value is a wrong length."""
        params = {'Sensor-Config_V1_S1/ColumnEn_1stChannel': '111111111111111111'}
        key = 'Sensor-Config_V1_S1/ColumnEn_1stChannel'
        self.test_fem.fem.hexitec_parameters[key] = '111111111111111111'

        with pytest.raises(HexitecFemError) as exc_info:
            first_channel = self.test_fem.fem.extract_channel_data(params, key)
            assert first_channel is None
        assert exc_info.type is HexitecFemError
        assert exc_info.value.args[0] == "Invalid length of value in '%s'" % key

    def test_convert_to_aspect_format(self):
        """Test function works."""
        test_cases = [
            # (input, output1, output2)
            (0, 48, 48),
            (5, 48, 53),
            (137, 56, 57),
            (255, 70, 70),
            (366, 49, 54),
            (666, 50, 57),
            (1666, 54, 56),
            (3865, 70, 49)
        ]
        for avalue, expected_1, expected_2 in test_cases:
            with self.subTest(f"{avalue} -> {expected_1}, {expected_2}"):
                self.assertEqual((expected_1, expected_2),
                                 self.test_fem.fem.convert_to_aspect_format(avalue))

    def test_translate_to_normal_hex(self):
        """Test function work OK.

        See HexitecFem.HEX_ASCII_CODE for valid values
        """
        value = 0x30
        translated_value = self.test_fem.fem.translate_to_normal_hex(value)
        assert translated_value == 0

        value = 0x39
        translated_value = self.test_fem.fem.translate_to_normal_hex(value)
        assert translated_value == 9

        value = 0x41
        translated_value = self.test_fem.fem.translate_to_normal_hex(value)
        assert translated_value == 10

        value = 0x46
        translated_value = self.test_fem.fem.translate_to_normal_hex(value)
        assert translated_value == 15

    def test_translate_to_normal_hex_fails_invalid_values(self):
        """Test function fails if provided value is out of range."""
        bad_values = [0x2F, 0x3A, 0x40, 0x47]
        for value in bad_values:
            with pytest.raises(HexitecFemError) as exc_info:
                translated_value = self.test_fem.fem.translate_to_normal_hex(value)
                assert translated_value is None
            assert exc_info.type is HexitecFemError
            assert exc_info.value.args[0] == "Invalid Hexadecimal value {0:X}".format(value)

    def test_convert_hv_to_hex(self):
        """Test function works ok."""
        hv = 14
        rc = self.test_fem.fem.convert_hv_to_hex(hv)
        assert rc == 0x002D

    def test_convert_bias_to_dac_values(self):
        """Test function works ok."""
        hv = 15
        expected_values = (48, 48, 51, 49)
        hv_msb, hv_lsb = self.test_fem.fem.convert_bias_to_dac_values(hv)
        assert hv_msb, hv_lsb == expected_values

    # TODO Update
    @patch('hexitec_vsr.VsrModule')
    def test_hv_on(self, mocked_vsr_module):
        """Test function works ok."""
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.convert_bias_to_dac_values = Mock()
        self.test_fem.fem.convert_bias_to_dac_values.return_value = [[1, 2], [3, 4]]
        self.test_fem.fem.hv_bias_enabled = False
        self.test_fem.fem.hv_on()
        self.test_fem.fem.vsr_list[0].hv_on.assert_called()
        self.test_fem.fem.convert_bias_to_dac_values.assert_called()
        assert self.test_fem.fem.hv_bias_enabled is True

    def test_hv_on_fails_if_not_connected(self):
        """Test function fails if no camera connection."""
        self.test_fem.fem.hardware_connected = False
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.hv_on()
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Can't switch HV on without a connection"

    def test_hv_on_fails_if_hardware_busy(self):
        """Test function fails if hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.hv_on()
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Can't switch HV on, Hardware busy"

    @patch('hexitec_vsr.VsrModule')
    def test_hv_off(self, mocked_vsr_module):
        """Test function works ok."""
        vsr_list = [mocked_vsr_module]
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.vsr_list = vsr_list
        self.test_fem.fem.hv_bias_enabled = True
        self.test_fem.fem.hv_off()
        self.test_fem.fem.vsr_list[0].hv_off.assert_called()
        assert self.test_fem.fem.hv_bias_enabled is False

    def test_hv_off_fails_if_not_connected(self):
        """Test function fails if no camera connection."""
        self.test_fem.fem.hardware_connected = False
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.hv_off()
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Can't switch HV off without a connection"

    def test_hv_off_fails_if_hardware_busy(self):
        """Test function fails if hardware busy."""
        self.test_fem.fem.hardware_connected = True
        self.test_fem.fem.hardware_busy = True
        with pytest.raises(ParameterTreeError) as exc_info:
            self.test_fem.fem.hv_off()
        assert exc_info.type is ParameterTreeError
        assert exc_info.value.args[0] == "Can't switch HV off, Hardware busy"

    def test_reset_error(self):
        """Test function works ok."""
        self.test_fem.fem._set_status_message("Some Error")
        self.test_fem.fem.reset_error()
        assert self.test_fem.fem._get_status_error() == ""

    def test_create_iso_timestamp(self):
        """Test function works ok."""
        timestamp = datetime.now(timezone.utc).astimezone().isoformat()
        ts = self.test_fem.fem.create_iso_timestamp()
        # Omit last 9 characters as microseconds differ (timezone info form final 6 characters)
        assert timestamp[:-9] == ts[:-9]


class TestHexitecFem(unittest.TestCase):

    def setUp(self):
        self.parent = MagicMock()
        self.config = {"farm_mode": "farm_mode.json"}
        self.test_fem = HexitecFem(self.parent, self.config)

    @patch("builtins.open", new_callable=mock_open, read_data='{"camera_ctrl_ip": 10.0.1.100}')
    def test_load_farm_mode_json_parameters_handles_json_decode_error(self, mock_open):
        with self.assertRaises(HexitecFemError) as context:
            self.test_fem.load_farm_mode_json_parameters()
        self.assertIn("Farm Mode: Bad json:", str(context.exception))

    @patch("psutil.net_if_addrs")
    def test_extract_interface_parameters_success(self, mock_net_if_addrs):
        mock_net_if_addrs.return_value = {
            "eth0": [
                MagicMock(family="AddressFamily.AF_INET", address="10.0.1.1"),
                MagicMock(family="AddressFamily.AF_PACKET", address="00:11:22:33:44:55")
            ]
        }
        ip_address, mac_address = self.test_fem.extract_interface_parameters("eth0")
        self.assertEqual(ip_address, "10.0.1.1")
        self.assertEqual(mac_address, "00:11:22:33:44:55")

    @patch("psutil.net_if_addrs")
    def test_extract_interface_parameters_handles_unknown_interface(self, mock_net_if_addrs):
        mock_net_if_addrs.return_value = {
            "eth0": [
                MagicMock(family="AddressFamily.AF_INET", address="10.0.1.1"),
                MagicMock(family="AddressFamily.AF_PACKET", address="00:11:22:33:44:55")
            ]
        }
        with self.assertRaises(HexitecFemError) as context:
            self.test_fem.extract_interface_parameters("eth1")
        self.assertIn("Unknown interface: 'eth1'!", str(context.exception))

    @patch("psutil.net_if_addrs")
    def test_extract_interface_parameters_handles_no_ip_address(self, mock_net_if_addrs):
        mock_net_if_addrs.return_value = {
            "eth0": [
                MagicMock(family="AddressFamily.AF_PACKET", address="00:11:22:33:44:55")
            ]
        }
        with self.assertRaises(ParameterTreeError) as context:
            self.test_fem.extract_interface_parameters("eth0")
        self.assertIn("Control Interface 'eth0' couldn't parse IP from 'None';Check power?", str(context.exception))

    @patch("psutil.net_if_addrs")
    def test_extract_interface_parameters_handles_no_mac_address(self, mock_net_if_addrs):
        mock_net_if_addrs.return_value = {
            "eth0": [
                MagicMock(family="AddressFamily.AF_INET", address="10.0.1.1")
            ]
        }
        with self.assertRaises(ParameterTreeError) as context:
            self.test_fem.extract_interface_parameters("eth0")
        self.assertIn("Control Interface 'eth0' couldn't parse MAC from 'None';Check power?", str(context.exception))
