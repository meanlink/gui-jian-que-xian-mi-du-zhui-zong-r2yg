from fastapi import APIRouter, Depends
from sqlalchemy import select
from src.config.database import get_db
from src.middlewares.auth import current_user, admin_only
from src.models import IntakeBatch
from src.schemas.intake import IntakeConfigInput
from src.services import intake
from src.services.audit import record
from src.utils.intake_serialization import (
    intake_batch_dict, intake_config_dict, intake_file_dict)

router = APIRouter(prefix='/intake')


@router.get('/config')
def config(db=Depends(get_db), u=Depends(current_user)):
    return intake_config_dict(intake.get_config(db))


@router.put('/config')
def update_config(data: IntakeConfigInput, db=Depends(get_db), u=Depends(admin_only)):
    cfg = intake.update_config(db, data)
    record(db, u.email, 'intake.config_update',
           {'exchange_dir': cfg.exchange_dir, 'enabled': cfg.enabled})
    db.commit()
    return intake_config_dict(cfg)


@router.get('/batches')
def batches(view: str | None = None, db=Depends(get_db), u=Depends(current_user)):
    rows = intake.list_batches(db, view)
    return {'counts': intake.counts_by_view(db),
            'items': [intake_batch_dict(b) for b in rows]}


@router.get('/batches/{id}')
def batch_detail(id: int, db=Depends(get_db), u=Depends(current_user)):
    detail = intake.batch_detail(db, id)
    b = detail['batch']
    return {
        **intake_batch_dict(b),
        'files': [intake_file_dict(f) for f in detail['files']],
        'dataset': ({'id': detail['dataset'].id, 'name': detail['dataset'].name,
                     'intake_status': detail['dataset'].intake_status,
                     'checksum': detail['dataset'].checksum}
                    if detail['dataset'] else None),
    }


@router.post('/scan')
def scan(db=Depends(get_db), u=Depends(admin_only)):
    record(db, u.email, 'intake.scan_manual', {})
    db.commit()
    return intake.trigger_scan()


@router.post('/batches/{id}/retry')
def retry(id: int, db=Depends(get_db), u=Depends(admin_only)):
    b = intake.retry_quarantine(db, id)
    record(db, u.email, 'intake.retry', {'id': id, 'handover_id': b.handover_id})
    db.commit()
    return intake_batch_dict(b)
