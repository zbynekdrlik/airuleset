"""Pool slot stanzas for the managed erp-test ssh block (#1455).

odoo-erp's erp-test box pool (odoo-erp#10845) gives a stream extra boxes
``erp-test-<user>-b`` .. ``erp-test-<user>-z``, restored from the stream's own
snapshot, so they take the same deploy user and key as the main box. ssh's
``?`` matches exactly one character: the slot suffix, never the main alias
and never another stream (``erp-test-david-?`` cannot match ``erp-test-david3``).
"""


def slot_stanzas(user, deploy_user, key_name):
    """Return the alias + FQDN slot stanzas, newline-terminated."""
    common = (
        f"    User {deploy_user}\n"
        f"    IdentityFile ~/.ssh/{key_name}\n"
        f"    StrictHostKeyChecking no\n"
    )
    return (
        f"Host erp-test-{user}-?\n"
        f"    HostName %h.newlevel.media\n"
        f"{common}"
        f"Host erp-test-{user}-?.newlevel.media\n"
        f"{common}"
    )
