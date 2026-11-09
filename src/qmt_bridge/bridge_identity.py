"""Unambiguous runtime labels for the independently versioned SDK and pipe.

Legacy client_bridge_version/server_bridge_version remain SDK compatibility
aliases. New labels put the actual pipe revision first; missing data is unknown.
"""


def deployment_version_fields(service):
    def value(name):
        v = getattr(service, name, None)
        return v if type(v) is str and v.strip() else None

    client_sdk = value('client_bridge_version')
    server_sdk = value('server_bridge_version')
    client_pipe = value('client_pipe_transport_version')
    server_pipe = value('server_pipe_transport_version')

    def label(pipe, sdk):
        return f"pipe {pipe or 'unknown'} / SDK {sdk or 'unknown'}"

    return dict(
        client_sdk_version=client_sdk,
        server_sdk_version=server_sdk,
        client_pipe_transport_version=client_pipe,
        server_pipe_transport_version=server_pipe,
        pipe_transport_version_match=(client_pipe == server_pipe)
        if client_pipe and server_pipe else None,
        client_version_label=label(client_pipe, client_sdk),
        server_version_label=label(server_pipe, server_sdk),
    )
