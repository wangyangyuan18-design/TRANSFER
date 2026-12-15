def classFactory(iface):
    from .transfer import TransferPlugin
    return TransferPlugin(iface)
