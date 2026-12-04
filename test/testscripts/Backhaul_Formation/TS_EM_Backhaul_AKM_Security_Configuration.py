# Copyright 2026 RDK Management
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import time
from rdkbmeshzap.common_utils import device_utils, report_logger
from rdkbmeshzap.common_utils.backhaul_utils import (
    get_backhaul_link_details,
    verify_backhaul_akm,
    verify_backhaul_association,
    verify_controller_connectivity,
    verify_bssid_owned_by_controller,
)

def test_em_backhaul_akm_security_configuration(initialize):
    """Verify configured backhaul AKM and successful wireless backhaul association."""
    report_logger.print_test("Entering test_em_backhaul_akm_security_configuration")
    # controller = "controller"
    try:
        agent = device_utils.get_enabled_extenders(initialize)[0]
        backhaul_iface = initialize.read_from_database(agent, "backhaul_interface")
        expected_ssid = initialize.read_from_database("controller", "mesh_backhaul_ssid")
        controller_ip = initialize.read_from_database("controller", "bridge_ip")

        report_logger.print_step("STEP 1: Verify AKM configuration")
        bh_bssid, _ = get_backhaul_link_details(initialize, agent, backhaul_iface)
        if not bh_bssid:
            report_logger.print_error(f"FAIL: {agent}: Backhaul is not connected on {backhaul_iface}, cannot find the Controller backhaul BSSID")
            raise AssertionError(f"{agent}: Backhaul is not connected on {backhaul_iface}")
        verify_bssid_owned_by_controller(initialize, agent, bh_bssid)
        controller_mac = initialize.read_from_database("controller", "2g_radio_mac")
        device_index = device_utils.retrieve_and_store_device_index(initialize, "controller", controller_mac)
        radio_index = initialize.get_radio_index("controller", bh_bssid)
        bss_index = initialize.get_bss_index("controller", bh_bssid)
        value = initialize.get_backhaul_akm("controller", device_index, radio_index, bss_index)

        report_logger.print_success(f"PASS: Configured AKM: {value}")

        report_logger.print_step("STEP 2: Verify wireless backhaul association")
        verify_backhaul_association(initialize, agent, backhaul_iface, expected_ssid)
        verify_backhaul_akm(initialize, agent, backhaul_iface, value, expected_ssid, bh_bssid)

        report_logger.print_step("STEP 3: Verify signal strength and link parameters")
        signal = initialize.get_iw_link_details(agent, backhaul_iface, "signal")
        freq = initialize.get_iw_link_details(agent, backhaul_iface, "freq")
        rates = initialize.get_iw_link_details(agent, backhaul_iface, "rates")
        tx_rates = [rate for direction, rate, _ in rates if direction.lower() == "tx"]

        report_logger.print_success(f"{agent}: signal={signal}, freq={freq}, tx_rates={tx_rates}")

        if not signal:
            report_logger.print_error(f"FAIL: {agent}: Signal strength information missing on {backhaul_iface}")
            raise AssertionError(f"{agent}: Signal strength information missing")
        if not freq or float(freq[0]) <= 0:
            report_logger.print_error(f"FAIL: {agent}: Frequency information missing or invalid on {backhaul_iface}: {freq}")
            raise AssertionError(f"{agent}: Frequency information missing")
        if not tx_rates or float(tx_rates[0]) <= 0:
            report_logger.print_error(f"FAIL: {agent}: Transmit bitrate information missing or invalid on {backhaul_iface}: {tx_rates}")
            raise AssertionError(f"{agent}: Transmit bitrate information missing")
        report_logger.print_success(f"PASS: Valid link information displayed (signal={signal[0]} dBm, freq={freq[0]} MHz, tx={tx_rates[0]})")

        report_logger.print_step("STEP 4: Verify Controller-Agent connectivity")
        verify_controller_connectivity(initialize, agent, controller_ip)

        report_logger.print_step("STEP 5: Verify Agent remains connected")
        time.sleep(30)
        verify_backhaul_association(initialize, agent, backhaul_iface, expected_ssid)
    except Exception as exc:
        report_logger.print_error(f"FAIL: test_em_backhaul_akm_security_configuration: {exc}")
        raise
    finally:
        report_logger.print_test("Exiting test_em_backhaul_akm_security_configuration")