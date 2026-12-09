# If not stated otherwise in this file or this component LICENSE file the
# following copyright and licenses apply:
#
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

import re
import shlex
import time
from scapy.all import Ether
from scapy.all import rdpcap
from rdkbmeshzap.common_utils import report_logger
from rdkbmeshzap.common_utils import device_utils
from rdkbmeshzap.common_utils.recovery_utils import get_recovery_kpi, RETRY_INTERVAL_SECONDS

ETHERTYPE_EAPOL = 0x888E  # IEEE 802.1X EAPOL (EAP over LAN) Ethernet type
EAPOL_TYPE_KEY = 3  # EAPOL packet type 3 = EAPOL-Key (carries the 4-Way Handshake frames)
BACKHAUL_INTERFACE_DOWN_WAIT_SECONDS = 10  # Seconds the backhaul interface stays down during the reassociation test

# Canonical AKM suites: sae (WPA3-Personal incl. SAE-EXT-KEY/FT), psk (WPA2-Personal), eap (802.1X enterprise)
AKM_ALIASES = {
    "sae": "sae", "sae-ext-key": "sae", "ft-sae": "sae",
    "psk": "psk", "wpa2-psk": "psk", "psk-sha256": "psk", "ft-psk": "psk",
    "eap": "eap", "dot1x": "eap", "wpa-eap": "eap", "802.1x": "eap", "eap-sha256": "eap",
}

def get_backhaul_link_details(initialize, agent, backhaul_iface):
    """
    Syntax: get_backhaul_link_details(initialize, agent, backhaul_iface)
    Description: Get the connected BSSID and SSID of the backhaul interface.
    Parameters: initialize - Testbed interface; agent - Agent device name;
                backhaul_iface - Agent backhaul interface.
    Return Value: A tuple of (bssid, ssid); each value is None when not available.
    Example: get_backhaul_link_details(initialize, "extender1", "wifi1.3")
    """
    bssids = initialize.get_iw_link_details(agent, backhaul_iface, "bssid")
    ssids = initialize.get_iw_link_details(agent, backhaul_iface, "ssid")
    return (bssids[0].lower() if bssids else None, ssids[0].strip() if ssids else None)

def canonical_akm_suites(value):
    """Return the set of canonical AKM suites in a configured value such as 'sae' or 'psk+sae'."""
    tokens = [t for t in re.split(r"[,+\s]+", str(value).strip().lower()) if t]
    return {AKM_ALIASES.get(t, f"unknown({t})") for t in tokens}

@device_utils.suppress_zaero_logs
def get_advertised_backhaul_akm(initialize, agent, backhaul_iface, bssid):
    """
    Syntax: get_advertised_backhaul_akm(initialize, agent, backhaul_iface, bssid)
    Description: Read the AKM suites advertised by the connected backhaul BSSID from 'iw scan dump' on the
                 Agent. No active scan is triggered (an off-channel scan drops the backhaul link that carries the management SSH); the cached scan dump is re-read until the BSSID is listed.
    Parameters: initialize - Testbed interface; agent - Agent device name; backhaul_iface - Agent backhaul
                interface; bssid - connected backhaul BSSID.
    Return Value: Set of canonical AKM suites (sae, psk, eap; unrecognised suites as unknown(<token>)); empty set if the BSSID has no entry.
    """
    iface = shlex.quote(backhaul_iface)
    # Filter on the device so only the connected BSS, its SSID and its AKM suites are returned (not the full scan dump)
    awk_filter = "BEGIN{b=tolower(b)} /^BSS /{p=(index(tolower($2),b)==1)} p&&(/^BSS /||/SSID:/||/Authentication suites/)"
    for attempt in range(1, 4):
        result = initialize.execute_command(
            agent, f"iw dev {iface} scan dump | awk -v b={shlex.quote(str(bssid))} {shlex.quote(awk_filter)}")
        text = str(result[0] if isinstance(result, (tuple, list)) else result)
        for block in re.split(r"(?m)^BSS ", text)[1:]:
            match = re.match(r"([0-9a-fA-F:]{17})", block)
            suite_lines = re.findall(r"Authentication suites:[ \t]*(.*)", block)
            if not match or not suite_lines or match.group(1).lower() != str(bssid).lower():
                continue
            # Collect suites from every security block (WPA and RSN); unrecognised suites are kept as unknown(<token>)
            # so they fail the allowed-set check instead of being ignored
            found = set()
            for suite_line in suite_lines:
                line = re.sub(r"\([^)]*\)", "", suite_line).replace("IEEE 802.1X", "802.1X")
                for token in line.split():
                    if "SAE" in token.upper():
                        found.add("sae")
                    elif "PSK" in token.upper():
                        found.add("psk")
                    elif "802.1X" in token.upper():
                        found.add("eap")
                    else:
                        found.add(f"unknown({token})")
            return found
        report_logger.print_info(f"INFO: {agent}: BSSID {bssid} not in scan results (attempt {attempt}/3)")
        time.sleep(3)
    return set()

def verify_backhaul_akm(initialize, agent, backhaul_iface, configured_akm, expected_ssid, bssid):
    """
    Syntax: verify_backhaul_akm(initialize, agent, backhaul_iface, configured_akm, expected_ssid, bssid)
    Description: Verify the AKM advertised by the controller backhaul BSS (from 'iw scan dump' on the Agent)
                 is allowed by the configured BackhaulAKMsAllowed value.
    Parameters: As get_advertised_backhaul_akm plus configured_akm - BackhaulAKMsAllowed value.
    Return Value: Advertised security families; raises AssertionError on mismatch.
    """
    advertised = get_advertised_backhaul_akm(initialize, agent, backhaul_iface, bssid)
    if not advertised:
        raise AssertionError(f"{agent}: No AKM suites found in scan results")
    allowed = canonical_akm_suites(configured_akm)
    if not advertised <= allowed:
        raise AssertionError(f"{agent}: Advertised AKM suites {sorted(advertised)} not allowed by {configured_akm}")
    report_logger.print_success(f"PASS: {agent} advertised AKM suites {sorted(advertised)} match configured AKM {configured_akm}")
    return sorted(advertised)

def verify_backhaul_association(initialize, agent, backhaul_iface, expected_ssid):
    """
    Syntax: verify_backhaul_association(initialize, agent, backhaul_iface, expected_ssid)
    Description: Verify association to the expected backhaul SSID.
    Parameters: initialize - Testbed interface; agent - Agent device name;
                backhaul_iface - Agent backhaul interface; expected_ssid - Expected backhaul SSID.
    Return Value: The iw dev link output for the backhaul interface.
    Example: verify_backhaul_association(initialize, "extender1", "wifi1.3", "mesh_backhaul")
    """
    if not initialize.get_wireless_backhaul_connection_status(agent, backhaul_iface):
        raise AssertionError(f"{agent}: Agent is not connected on {backhaul_iface}")
    _, ssid = get_backhaul_link_details(initialize, agent, backhaul_iface)
    if ssid is None:
        raise AssertionError(f"{agent}: SSID not found in link output")
    if ssid != expected_ssid:
        raise AssertionError(f"{agent}: Agent is not connected to expected SSID {expected_ssid!r}; got {ssid!r}")
    report_logger.print_success(f"PASS: {agent} is connected to {ssid!r} on {backhaul_iface}")
    return initialize.get_iw_dev_link_info(agent, backhaul_iface)

def verify_controller_connectivity(initialize, agent, controller_ip):
    """
    Syntax: verify_controller_connectivity(initialize, agent, controller_ip)
    Description: Verify the agent can reach the controller by ping with 0% packet loss.
    Parameters: initialize - Testbed interface; agent - Agent device name;
                controller_ip - Controller bridge IP address.
    Return Value: None; raises AssertionError when the ping output is missing or shows packet loss.
    Example: verify_controller_connectivity(initialize, "extender1", "192.168.1.1")
    """
    ping_output = initialize.execute_command(agent, f"ping -c 4 -W 2 {shlex.quote(controller_ip)}")
    match = re.search(r"(\d+(?:\.\d+)?)%\s+packet loss", ping_output)
    if not match:
        raise AssertionError(f"Packet loss value not found in ping output:\n{ping_output}")
    if float(match.group(1)) != 0:
        raise AssertionError(f"Controller-Agent connectivity failed: {match.group(1)}% packet loss\n{ping_output}")
    report_logger.print_success(f"PASS: {agent} reached controller {controller_ip} with 0% packet loss")

def wait_for_reconnect(initialize, agent, backhaul_iface, expected_ssid):
    """
    Syntax: wait_for_reconnect(initialize, agent, backhaul_iface, expected_ssid)
    Description: Wait for backhaul reconnection to the expected SSID within the agent recovery KPI.
    Parameters: initialize - Testbed interface; agent - Agent device name;
                backhaul_iface - Agent backhaul interface; expected_ssid - SSID to reconnect to.
    Return Value: A tuple of (bssid, ssid) on reconnection, otherwise None after logging the error.
    Example: wait_for_reconnect(initialize, "extender1", "wifi1.3", "mesh_backhaul")
    """
    recovery_kpi = get_recovery_kpi(initialize, "agent")
    deadline = time.monotonic() + recovery_kpi
    last_state = "no link information"
    while time.monotonic() < deadline:
        try:
            bssid, ssid = get_backhaul_link_details(initialize, agent, backhaul_iface)
            last_state = f"bssid={bssid}, ssid={ssid}"
            if bssid and ssid == expected_ssid:
                report_logger.print_success(f"PASS: {agent} reconnected: {last_state}")
                return bssid, ssid
        except Exception as exc:
            last_state = f"command temporarily unavailable: {exc}"
            report_logger.print_info(f"INFO: {agent}: {last_state}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(RETRY_INTERVAL_SECONDS, remaining))
    report_logger.print_error(f"FAIL: {agent}: Backhaul did not reconnect within {recovery_kpi} seconds. Last link state: {last_state}")
    return None

def count_eapol_key_frames(pcap_path):
    """
    Syntax: count_eapol_key_frames(pcap_path)
    Description: Count EAPOL-Key frames in a packet capture.
    Parameters: pcap_path - Path to the local pcap file.
    Return Value: The number of EAPOL-Key frames.
    Example: count_eapol_key_frames("capture.pcapng")
    """
    count = 0
    for pkt in rdpcap(pcap_path):
        if not pkt.haslayer(Ether) or pkt[Ether].type != ETHERTYPE_EAPOL:
            continue
        payload = bytes(pkt[Ether].payload)
        if len(payload) >= 2 and payload[1] == EAPOL_TYPE_KEY:
            count += 1
    return count

def verify_eapol_handshake(pcap_path):
    """
    Syntax: verify_eapol_handshake(pcap_path)
    Description: Verify EAPOL authentication activity following reassociation.
    Parameters: pcap_path - Path to the local pcap file.
    Return Value: The number of EAPOL-Key frames found.
    Example: verify_eapol_handshake("capture.pcapng")
    """
    frame_count = count_eapol_key_frames(pcap_path)
    report_logger.print_info(f"INFO: Captured EAPOL-Key frames in {pcap_path}: {frame_count}")
    if frame_count < 2:
        raise AssertionError(f"Expected a complete EAPOL authentication exchange after reassociation. Found {frame_count} frame(s).")
    report_logger.print_success(f"PASS: EAPOL authentication exchange found ({frame_count} EAPOL-Key frames)")
    return frame_count

def get_bssid_owner(initialize, bssid, devices):
    """
    Syntax: get_bssid_owner(initialize, bssid, devices)
    Description: Identify which device owns a BSSID by scanning all wireless interfaces (including MLD link addresses).
    Parameters: initialize - Testbed interface; bssid - BSSID to resolve; devices - Candidate owner devices.
    Return Value: The owning device name, or None when no candidate owns the BSSID.
    Example: get_bssid_owner(initialize, "02:02:21:52:a6:48", ["controller", "extender1"])
    """
    for device in devices:
        try:
            interfaces = initialize.get_wireless_interfaces_list(device)
        except Exception as exc:
            report_logger.print_info(f"INFO: {device}: could not list wireless interfaces: {exc}")
            continue
        for interface in interfaces:
            try:
                output = initialize.get_iw_dev_interface_info(device, interface)
            except Exception as exc:
                report_logger.print_info(f"INFO: {device}: could not read {interface} info: {exc}")
                continue
            if re.search(rf"\baddr\s+{re.escape(bssid)}\b", str(output), re.IGNORECASE):
                return device
    return None

def verify_bssid_owned_by_controller(initialize, agent, bssid, controller="controller"):
    """
    Syntax: verify_bssid_owned_by_controller(initialize, agent, bssid, controller="controller")
    Description: Verify a connected BSSID belongs to the Controller, not to another Agent (multi-hop).
    Parameters: initialize - Testbed interface; agent - Agent device name; bssid - Connected BSSID;
                controller - Controller device name.
    Return Value: None; raises AssertionError when the BSSID is not a Controller BSS.
    Example: verify_bssid_owned_by_controller(initialize, "extender1", "02:02:21:52:a6:48")
    """
    if get_bssid_owner(initialize, bssid, [controller]):
        report_logger.print_success(f"PASS: {agent} BSSID {bssid} belongs to {controller}")
        return
    other_agents = [device for device in device_utils.get_enabled_extenders(initialize) if device != agent]
    owner = get_bssid_owner(initialize, bssid, other_agents)
    raise AssertionError(f"{agent}: BSSID {bssid} does not belong to {controller} (owner: {owner or 'unknown'})")

def get_bssid_mesh_owner(initialize, agent, bssid, controller="controller"):
    """
    Syntax: get_bssid_mesh_owner(initialize, agent, bssid, controller="controller")
    Description: Identify which mesh device (Controller or another Agent) owns the BSSID an Agent is connected to.
    Parameters: initialize - Testbed interface; agent - Agent device name; bssid - Connected BSSID;
                controller - Controller device name.
    Return Value: The owning device name; raises AssertionError when no mesh device owns the BSSID.
    Example: get_bssid_mesh_owner(initialize, "extender1", "02:02:21:52:a6:48")
    """
    other_agents = [device for device in device_utils.get_enabled_extenders(initialize) if device != agent]
    owner = get_bssid_owner(initialize, bssid, [controller] + other_agents)
    if not owner:
        raise AssertionError(f"{agent}: BSSID {bssid} does not belong to any mesh device")
    return owner

def get_controller_connected_extender(initialize, controller="controller"):
    """
    Syntax: get_controller_connected_extender(initialize, controller="controller")
    Description: Select the first enabled extender whose backhaul is connected directly to a Controller BSS,
                 so tests stay valid when a second extender is daisy-chained behind another Agent.
    Parameters: initialize - Testbed interface; controller - Controller device name.
    Return Value: Extender device name; raises AssertionError if none is attached to the Controller.
    Example: get_controller_connected_extender(initialize)
    """
    extenders = device_utils.get_enabled_extenders(initialize)
    for agent in extenders:
        try:
            backhaul_iface = initialize.read_from_database(agent, "backhaul_interface")
            bssid, _ = get_backhaul_link_details(initialize, agent, backhaul_iface)
            parent = get_bssid_owner(initialize, bssid, [controller]) if bssid else None
        except Exception as exc:
            report_logger.print_info(f"INFO: {agent}: could not resolve parent device: {exc}")
            continue
        if parent == controller:
            report_logger.print_info(f"INFO: Selected {agent} (connected to {controller} BSSID {bssid}) from {extenders}")
            return agent
        report_logger.print_info(f"INFO: {agent} is not connected directly to {controller} (BSSID {bssid}), skipping")
    raise AssertionError(f"No enabled extender among {extenders} is connected directly to {controller}")