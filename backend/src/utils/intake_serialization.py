def intake_config_dict(c):
    return {k: getattr(c, k) for k in (
        'id', 'exchange_dir', 'staging_dir', 'quarantine_dir', 'archive_dir',
        'receipt_dir', 'scan_interval', 'enabled', 'updated_at')}


def intake_batch_dict(b):
    return {
        'id': b.id,
        'handover_id': b.handover_id,
        'status': b.status,
        'expected_files': b.expected_files,
        'expected_records': b.expected_records,
        'received_files': b.received_files,
        'manifest_checksum': b.manifest_checksum,
        'dataset_id': b.dataset_id,
        'receipt_path': b.receipt_path,
        'reason': b.reason,
        'attempts': b.attempts,
        'created_at': b.created_at,
        'updated_at': b.updated_at,
        'completed_at': b.completed_at,
    }


def intake_file_dict(f):
    return {
        'id': f.id,
        'batch_id': f.batch_id,
        'role': f.role,
        'original_name': f.original_name,
        'checksum': f.checksum,
        'size_bytes': f.size_bytes,
        'status': f.status,
        'stored_path': f.stored_path,
        'detail': f.detail,
        'updated_at': f.updated_at,
    }
