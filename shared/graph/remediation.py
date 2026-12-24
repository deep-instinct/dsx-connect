"""Drive-qualified, same-drive quarantine for protected SharePoint assets."""
from urllib.parse import quote, unquote, urlsplit
from shared.graph.drive_inventory import InventoryInputError, normalize_path, within
from shared.graph.drive import build_drive_item_path


async def move_protected_item(client, tenant_id, location, root, destination, filename):
    source = urlsplit(location)
    parts = source.path.strip('/').split('/', 1)
    if (source.scheme not in {'spitem', 'sharepoint'} or unquote(source.netloc) != tenant_id or len(parts) != 2
            or not all(parts) or source.query or source.fragment):
        raise InventoryInputError('invalid_sharepoint_item')
    drive, item_id = map(unquote, parts)
    source_is_path = source.scheme == 'sharepoint'
    if not source_is_path and '/' in item_id:
        raise InventoryInputError('invalid_sharepoint_item')
    inv = await client.inventory(root)  # Validates tenant, host, site and drive.
    if drive != inv.drive_id:
        raise InventoryInputError('quarantine_drive_mismatch')
    root_path = inv.scope_path(root)
    destination = normalize_path(destination)
    if not within(destination, root_path):
        raise InventoryInputError('quarantine_outside_protected_root')
    if not filename or '/' in filename or '\\' in filename or filename in {'.', '..'}:
        raise InventoryInputError('invalid_quarantine_filename')
    base = client.graph_url('drives/' + quote(drive, safe=''))
    item_url = base + '/items/' + quote(item_id, safe='')
    session = await client.get_client()
    response = await session.get(inv.item_url(normalize_path(item_id)) if source_is_path else item_url)
    response.raise_for_status()
    item = response.json()
    item_url = base + '/items/' + quote(item['id'], safe='')
    if 'file' not in item or 'remoteItem' in item:
        raise InventoryInputError('quarantine_requires_local_file')
    source_path = build_drive_item_path(item.get('parentReference') or {}, item.get('name') or '')
    if not within(source_path, root_path):
        raise InventoryInputError('source_outside_protected_root')
    if source_path == destination + '/' + filename:
        return item  # Retry after an already completed move.
    # Resolve/create each destination component. Conflicts never overwrite files.
    folder = await inv.get(inv.item_url(''))
    path = ''
    components = destination.split('/') if destination else []
    if len(components) > 64:
        raise InventoryInputError('quarantine_path_too_deep')
    for component in components:
        path = '/'.join(p for p in (path, component) if p)
        response = await session.get(inv.item_url(path))
        if response.status_code == 404:
            response = await session.post(base + '/items/' + quote(folder['id'], safe='') + '/children',
                json={'name': component, 'folder': {}, '@microsoft.graph.conflictBehavior': 'fail'})
            if response.status_code == 409:
                response = await session.get(inv.item_url(path))
        response.raise_for_status()
        folder = response.json()
        if 'folder' not in folder or 'remoteItem' in folder:
            raise InventoryInputError('quarantine_destination_not_folder')
    response = await session.patch(item_url,
        headers={'If-Match': item['eTag']} if item.get('eTag') else {},
        json={'parentReference': {'id': folder['id']}, 'name': filename,
              '@microsoft.graph.conflictBehavior': 'fail'})
    response.raise_for_status()
    return response.json()
