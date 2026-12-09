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

from rdkbmeshzap.common_utils import device_utils, report_logger
from rdkbmeshzap.common_utils.backhaul_utils import (
    get_backhaul_link_details,
    get_bssid_mesh_owner,
    verify_backhaul_akm,
    verify_backhaul_association,
    verify_controller_connectivity,
)

def test_em_backhaul_akm_security_configuration(initialize):
    """Verify configured backhaul AKM and successful wireless backhaul association on every extender."""
    report_logger.print_test("Entering test_em_backhaul_akm_security_configuration")
    try:
        agents = device_utils.get_enabled_extenders(initialize)
        if not agents:
            report_logger.print_error("No backhaul agents are marked present in the database")
            return
        expected_ssid = initialize.read_from_database("controller", "mesh_backhaul_ssid")
        controller_ip = initialize.read_from_database("controller", "bridge_ip")
        controller_mac = initialize.read_from_database("controller", "2g_radio_mac")
        links = {}       # agent -> (backhaul_iface, bssid)
        akms = {}        # agent -> configured AKM
        chained = []     # agents whose upstream BSS belongs to another extender

        report_logger.print_step("STEP 1: Verify AKM configuration for each Agent")
        for agent in agents:
            try:
                backhaul_iface = initialize.read_from_database(agent, "backhaul_interface")
                bh_bssid, _ = get_backhaul_link_details(initialize, agent, backhaul_iface)
                if not bh_bssid:
                    report_logger.print_error(f"FAIL: {agent}: Backhaul is not connected on {backhaul_iface}")
                    continue
                links[agent] = (backhaul_iface, bh_bssid)
                owner = get_bssid_mesh_owner(initialize, agent, bh_bssid)
                if owner != "controller":
                    # Daisy-chained: the Controller BSS data model does not describe this upstream BSS.
                    chained.append(agent)
                    report_logger.print_info(f"INFO: {agent}: Upstream BSS {bh_bssid} is owned by {owner}, reusing the Controller-configured AKM")
                    continue
                device_index = device_utils.retrieve_and_store_device_index(initialize, "controller", controller_mac)
                radio_index = initialize.get_radio_index("controller", bh_bssid)
                bss_index = initialize.get_bss_index("controller", bh_bssid)
                akms[agent] = initialize.get_backhaul_akm("controller", device_index, radio_index, bss_index)
                report_logger.print_success(f"PASS: {agent}: Configured AKM: {akms[agent]}")
            except Exception as exc:
                report_logger.print_error(f"FAIL: {agent}: {exc}")
        if chained and akms:
            shared_akm = next(iter(akms.values()))
            for agent in chained:
                akms[agent] = shared_akm
        elif chained:
            for agent in chained:
                report_logger.print_error(f"FAIL: {agent}: No Controller-attached extender available to determine the configured AKM")

        report_logger.print_step("STEP 2: Verify wireless backhaul association and advertised AKM for each Agent")
        for agent in agents:
            if agent not in links or agent not in akms:
                continue
            backhaul_iface, bh_bssid = links[agent]
            try:
                verify_backhaul_association(initialize, agent, backhaul_iface, expected_ssid)
                verify_backhaul_akm(initialize, agent, backhaul_iface, akms[agent], expected_ssid, bh_bssid)
            except Exception as exc:
                report_logger.print_error(f"FAIL: {agent}: {exc}")

        report_logger.print_step("STEP 3: Verify signal strength and link parameters for each Agent")
        for agent in agents:
            if agent not in links:
                continue
            backhaul_iface, _ = links[agent]
            try:
                signal = initialize.get_iw_link_details(agent, backhaul_iface, "signal")
                freq = initialize.get_iw_link_details(agent, backhaul_iface, "freq")
                rates = initialize.get_iw_link_details(agent, backhaul_iface, "rates")
                tx_rates = [rate for direction, rate, _ in rates if direction.lower() == "tx"]
                report_logger.print_info(f"INFO: {agent}: signal={signal}, freq={freq}, tx_rates={tx_rates}")
                if not signal:
                    raise AssertionError("Signal strength information missing")
                if not freq or float(freq[0]) <= 0:
                    raise AssertionError("Frequency information missing")
                if not tx_rates or float(tx_rates[0]) <= 0:
                    raise AssertionError("Transmit bitrate information missing")
                report_logger.print_success(f"PASS: {agent}: Valid link information (signal={signal[0]} dBm, freq={freq[0]} MHz, tx={tx_rates[0]})")
            except Exception as exc:
                report_logger.print_error(f"FAIL: {agent}: {exc}")

        report_logger.print_step("STEP 4: Verify Controller-Agent connectivity for each Agent")
        for agent in agents:
            if agent not in links:
                continue
            try:
                verify_controller_connectivity(initialize, agent, controller_ip)
                report_logger.print_success(f"PASS: {agent}: Controller connectivity verified")
            except Exception as exc:
                report_logger.print_error(f"FAIL: {agent}: {exc}")
    except Exception as exc:
        report_logger.print_error(f"FAIL: test_em_backhaul_akm_security_configuration: {exc}")
        raise
    finally:
        report_logger.print_test("Exiting test_em_backhaul_akm_security_configuration")