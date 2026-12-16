"""Keep Morse's mmnetif state out of lwIP's ``netif->state``.

ESP-IDF stores its ``esp_netif`` pointer in ``netif->state`` unless the bridge or
PPP options are enabled (``LWIP_ESP_NETIF_DATA`` in lwipopts.h). Morse's
``mmnetif_init()`` stores its own ``struct netif_state`` in the same field. ESP-IDF
registers a netif callback for every interface, so when DHCP binds it reads Morse's
struct as an ``esp_netif`` and follows garbage pointers (LoadProhibited in
``esp_netif_internal_dhcpc_cb``).

mmnetif supports exactly one interface (``mmnetif_init`` returns ``ERR_IF`` if
called twice), so its state can live in a file-static variable and ``netif->state``
can stay ``NULL``, which is what ESP-IDF's callback treats as "not mine".

The enabling ESP-IDF options (bridge, PPP) don't work here: the bridge glue needs
the Ethernet driver, which ESPHome leaves out of non-Ethernet builds.

This module has no ESPHome imports so it can be tested against the SDK source.
"""

from pathlib import Path

MARKER = "HALOW PATCH: mmnetif state is not stored in netif->state"
RELATIVE_PATH = Path("src") / "mmipal" / "lwip" / "mmnetif.c"

_GETTER_OLD = """static struct netif_state *get_netif_state(struct netif *netif)
{
    MMOSAL_ASSERT(netif->state != NULL);
    return (struct netif_state *)netif->state;
}
"""
_GETTER_NEW = """/* %s.
 * ESP-IDF keeps its esp_netif pointer in netif->state, so using that field here
 * makes its DHCP callback read this struct as an esp_netif. There is only ever
 * one mmnetif (mmnetif_init refuses a second), so a static is enough. */
static struct netif_state s_netif_state;

static struct netif_state *get_netif_state(struct netif *netif)
{
    (void)netif;
    return &s_netif_state;
}
""" % MARKER

_ALLOC_OLD = """    struct netif_state *state = (struct netif_state *)mmosal_calloc(1, sizeof(*state));
    MMOSAL_ASSERT(state != NULL);
    state->tx_qos_tid = MMWLAN_TX_DEFAULT_QOS_TID;
    state->vif = MMWLAN_VIF_UNSPECIFIED;
    netif->state = state;
"""
_ALLOC_NEW = """    struct netif_state *state = &s_netif_state;
    state->tx_qos_tid = MMWLAN_TX_DEFAULT_QOS_TID;
    state->vif = MMWLAN_VIF_UNSPECIFIED;
"""


def patch_mmnetif(framework_path):
    """Patch mmnetif.c in the SDK's ``framework`` folder. Idempotent.

    Returns True if the file was changed, False if it was already patched.
    Raises ValueError if the expected code isn't there (a different SDK version),
    rather than building firmware that crashes when DHCP binds.
    """
    path = Path(framework_path) / RELATIVE_PATH
    if not path.is_file():
        raise ValueError(f"{path} not found; is this the MM-IoT-SDK framework folder?")

    text = path.read_text()  # universal newlines: CRLF is read as LF
    if MARKER in text:
        return False

    for name, old in (("get_netif_state()", _GETTER_OLD), ("state allocation", _ALLOC_OLD)):
        count = text.count(old)
        if count != 1:
            raise ValueError(
                f"Cannot patch {path}: expected the {name} code exactly once, found "
                f"{count}. This component's patch is written for the pinned "
                "MM-IoT-SDK commit; see PATCHES.md item 24."
            )

    text = text.replace(_GETTER_OLD, _GETTER_NEW).replace(_ALLOC_OLD, _ALLOC_NEW)
    path.write_text(text, newline="\n")
    return True
