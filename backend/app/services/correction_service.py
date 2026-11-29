"""
Citizen–Administrator Post-Submission Report Correction Service
---------------------------------------------------------------
Implements a FixMyStreet-inspired distinction between original infrastructure
defect reports and subsequent audited metadata corrections:
- Citizens may request corrections ONLY to strict allowlisted metadata fields
  (location_name, landmark, description, latitude, longitude) with a reason.
- Original photographs, AI detections, confidence scores, bounding boxes,
  RVSI scores, FHWA measurements, professional reviews, Inspection Notebook
  records, and report lifecycle statuses are strictly immutable.
- Administrators exclusively approve or reject requests via concurrency-safe
  atomic state transitions (Pending -> Approved | Rejected).
- Material geographic relocations (>25m) are restricted on Verified/Under Review
  reports, and all coordinate changes are blocked on Resolved reports.
"""

import math
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..models.report import InfrastructureReport
from .database import db_service
from .notification_service import notification_service


CORRECTION_COLLECTION = 'report_correction_requests'

STATUS_PENDING = 'Pending'
STATUS_APPROVED = 'Approved'
STATUS_REJECTED = 'Rejected'

ALLOWED_CORRECTION_FIELDS = {
    'location_name',
    'landmark',
    'description',
    'latitude',
    'longitude',
}

ALLOWED_REQUEST_KEYS = ALLOWED_CORRECTION_FIELDS | {'reason'}

FIELD_LABELS = {
    'location_name': 'Location / Road Name',
    'landmark': 'Landmark / Reference',
    'description': 'Defect Description',
    'latitude': 'Latitude',
    'longitude': 'Longitude',
}

PROTECTED_ENGINEERING_STATUSES = {
    InfrastructureReport.STATUS_VERIFIED,
    InfrastructureReport.STATUS_UNDER_REVIEW,
    InfrastructureReport.STATUS_RESOLVED,
}

MAX_PROTECTED_REFINEMENT_METERS = 25.0

_MOCK_DECISION_LOCK = threading.Lock()


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Computes great-circle distance in meters between two WGS84 coordinates."""
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _contains_mongo_operator(obj: Any) -> bool:
    """Recursively rejects any MongoDB $-prefixed operator keys in untrusted JSON."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and (k.startswith('$') or '.' in k):
                return True
            if _contains_mongo_operator(v):
                return True
    elif isinstance(obj, list):
        for item in obj:
            if _contains_mongo_operator(item):
                return True
    return False


def extract_current_correctable_values(report: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts the current allowlisted metadata snapshot from a report document."""
    meta = report.get('metadata') or {}
    lat = report.get('latitude')
    if lat is None:
        lat = meta.get('latitude')
    lng = report.get('longitude')
    if lng is None:
        lng = meta.get('longitude')
    try:
        lat = round(float(lat), 6) if lat is not None and str(lat).strip() != '' else None
    except (TypeError, ValueError):
        lat = None
    try:
        lng = round(float(lng), 6) if lng is not None and str(lng).strip() != '' else None
    except (TypeError, ValueError):
        lng = None

    return {
        'location_name': str(meta.get('location_name') or report.get('location') or '').strip(),
        'landmark': str(meta.get('landmark') or '').strip(),
        'description': str(report.get('description') or '').strip(),
        'latitude': lat,
        'longitude': lng,
    }


def check_geographic_safety(
    canonical_status: str,
    orig_lat: Optional[float],
    orig_lng: Optional[float],
    prop_lat: Optional[float],
    prop_lng: Optional[float],
) -> Tuple[bool, Optional[str], Optional[float]]:
    """
    Validates whether a coordinate change is safe given the report's lifecycle status.
    Returns (is_safe, error_message, distance_meters).
    """
    coords_changed = (
        (prop_lat is not None and (orig_lat is None or abs(prop_lat - orig_lat) > 1e-6))
        or (prop_lng is not None and (orig_lng is None or abs(prop_lng - orig_lng) > 1e-6))
    )
    if not coords_changed:
        return True, None, 0.0

    dist_m = None
    if orig_lat is not None and orig_lng is not None and prop_lat is not None and prop_lng is not None:
        dist_m = round(haversine_meters(orig_lat, orig_lng, prop_lat, prop_lng), 2)

    if canonical_status == InfrastructureReport.STATUS_RESOLVED:
        return (
            False,
            "Geographic coordinates cannot be changed on a Resolved report because remediation and case closure are already complete.",
            dist_m,
        )

    if canonical_status in (InfrastructureReport.STATUS_VERIFIED, InfrastructureReport.STATUS_UNDER_REVIEW):
        if dist_m is None or dist_m > MAX_PROTECTED_REFINEMENT_METERS:
            dist_label = f"{dist_m:.1f}m" if dist_m is not None else "material shift"
            return (
                False,
                (
                    f"Geographic relocation ({dist_label}) exceeds the {int(MAX_PROTECTED_REFINEMENT_METERS)}m "
                    f"refinement limit for '{canonical_status}' reports. Relocating a defect that is already "
                    "verified or under professional inspection is restricted to preserve engineering evidence integrity."
                ),
                dist_m,
            )

    return True, None, dist_m


def validate_correction_submission(
    raw_payload: Any,
    live_report: Dict[str, Any],
) -> Tuple[bool, Optional[str], int, Optional[Dict[str, Any]]]:
    """
    Strictly validates a Citizen correction-request payload against the allowlist
    and current report state.
    Returns (ok, error_msg, http_status, validated_bundle).
    """
    if not isinstance(raw_payload, dict):
        return False, "Invalid JSON payload.", 400, None

    if _contains_mongo_operator(raw_payload):
        return False, "Unauthorized operator or nested field notation detected.", 400, None

    unknown_keys = set(raw_payload.keys()) - ALLOWED_REQUEST_KEYS
    if unknown_keys:
        sorted_unknown = ', '.join(sorted(unknown_keys))
        return (
            False,
            f"Protected or unsupported fields cannot be modified: {sorted_unknown}.",
            400,
            None,
        )

    reason = str(raw_payload.get('reason') or '').strip()
    if len(reason) < 5:
        return False, "Please provide a brief reason (at least 5 characters) explaining the requested correction.", 400, None
    if len(reason) > 500:
        return False, "Correction reason must be 500 characters or fewer.", 400, None

    original = extract_current_correctable_values(live_report)
    proposed = dict(original)
    changed_fields: List[str] = []

    if 'location_name' in raw_payload and raw_payload['location_name'] is not None:
        val = str(raw_payload['location_name']).strip()
        if len(val) < 3 or len(val) > 200:
            return False, "Location / road name must be between 3 and 200 characters.", 400, None
        if val != original['location_name']:
            proposed['location_name'] = val
            changed_fields.append('location_name')

    if 'landmark' in raw_payload and raw_payload['landmark'] is not None:
        val = str(raw_payload['landmark']).strip()
        if len(val) > 200:
            return False, "Landmark must be 200 characters or fewer.", 400, None
        if val != original['landmark']:
            proposed['landmark'] = val
            changed_fields.append('landmark')

    if 'description' in raw_payload and raw_payload['description'] is not None:
        val = str(raw_payload['description']).strip()
        if len(val) < 3 or len(val) > 1000:
            return False, "Defect description must be between 3 and 1000 characters.", 400, None
        if val != original['description']:
            proposed['description'] = val
            changed_fields.append('description')

    lat_provided = 'latitude' in raw_payload and raw_payload['latitude'] is not None and str(raw_payload['latitude']).strip() != ''
    lng_provided = 'longitude' in raw_payload and raw_payload['longitude'] is not None and str(raw_payload['longitude']).strip() != ''
    if lat_provided != lng_provided:
        return False, "Both latitude and longitude must be provided together when updating coordinates.", 400, None

    if lat_provided and lng_provided:
        try:
            new_lat = round(float(raw_payload['latitude']), 6)
            new_lng = round(float(raw_payload['longitude']), 6)
        except (TypeError, ValueError):
            return False, "Latitude and longitude must be valid numeric coordinates.", 400, None
        if not (-90.0 <= new_lat <= 90.0) or not (-180.0 <= new_lng <= 180.0):
            return False, "Coordinates out of valid geographic range (lat: -90..90, lng: -180..180).", 400, None

        lat_changed = original['latitude'] is None or abs(new_lat - original['latitude']) > 1e-6
        lng_changed = original['longitude'] is None or abs(new_lng - original['longitude']) > 1e-6
        if lat_changed:
            proposed['latitude'] = new_lat
            changed_fields.append('latitude')
        if lng_changed:
            proposed['longitude'] = new_lng
            changed_fields.append('longitude')

    if not changed_fields:
        return False, "At least one permitted field must differ from the current report values.", 400, None

    canonical_status = InfrastructureReport.normalize_lifecycle_status(live_report.get('status'))
    has_coord_change = 'latitude' in changed_fields or 'longitude' in changed_fields
    geo_ok, geo_err, dist_m = check_geographic_safety(
        canonical_status,
        original['latitude'],
        original['longitude'],
        proposed['latitude'] if has_coord_change else original['latitude'],
        proposed['longitude'] if has_coord_change else original['longitude'],
    )
    if not geo_ok:
        return False, geo_err, 409, None

    return True, None, 200, {
        'original_values': original,
        'proposed_values': proposed,
        'changed_fields': changed_fields,
        'has_coordinate_change': has_coord_change,
        'distance_meters': dist_m,
        'reason': reason,
        'report_status_at_request': canonical_status,
    }


def create_correction_request(
    live_report: Dict[str, Any],
    current_user: Dict[str, Any],
    validated: Dict[str, Any],
) -> Dict[str, Any]:
    """Persists a new Pending correction request without modifying the original report."""
    report_id = str(live_report.get('_id') or live_report.get('report_id'))
    meta = live_report.get('metadata') or {}
    display_id = (
        live_report.get('display_id')
        or meta.get('display_id')
        or f"REP-{datetime.now(timezone.utc).year}-{report_id[-4:].upper()}"
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    req_id = f"corr_{uuid.uuid4().hex[:12]}"
    user_id = str(current_user.get('_id') or current_user.get('user_id'))
    user_name = current_user.get('name') or 'Citizen Reporter'
    user_email = current_user.get('email') or ''

    doc = {
        '_id': req_id,
        'request_id': req_id,
        'report_id': report_id,
        'display_id': display_id,
        'status': STATUS_PENDING,
        'original_values': validated['original_values'],
        'proposed_values': validated['proposed_values'],
        'approved_values': None,
        'changed_fields': validated['changed_fields'],
        'has_coordinate_change': validated['has_coordinate_change'],
        'distance_meters': validated['distance_meters'],
        'reason': validated['reason'],
        'requested_by_id': user_id,
        'requested_by_name': user_name,
        'requested_by_email': user_email,
        'report_status_at_request': validated['report_status_at_request'],
        'created_at': now_iso,
        'reviewed_by_id': None,
        'reviewed_by_name': None,
        'decision': None,
        'rejection_reason': '',
        'decided_at': None,
    }
    db_service.insert(CORRECTION_COLLECTION, doc)

    # Notify submitting Citizen that request is pending
    changed_labels = ', '.join(FIELD_LABELS.get(f, f) for f in validated['changed_fields'])
    notification_service.create_notification(
        user_id=user_id,
        report_id=report_id,
        event_type='correction_submitted',
        title='Correction Request Submitted',
        message=(
            f"Your correction request for {display_id} ({changed_labels}) has been submitted "
            "and is pending Administrator review. Original report evidence remains unchanged."
        ),
        metadata={'request_id': req_id, 'status': STATUS_PENDING, 'display_id': display_id},
    )

    # Notify Administrators of pending correction request
    for admin_u in db_service.find('users', {'role': 'admin'}):
        admin_uid = str(admin_u.get('_id') or admin_u.get('user_id') or '')
        if admin_uid:
            notification_service.create_notification(
                user_id=admin_uid,
                report_id=report_id,
                event_type='correction_requested',
                title='Report Correction Pending Review',
                message=(
                    f"{user_name} requested a metadata correction on {display_id} "
                    f"({changed_labels}). Review in the Admin Dashboard."
                ),
                metadata={'request_id': req_id, 'status': STATUS_PENDING, 'display_id': display_id},
            )

    return doc


def enrich_correction_request(req_doc: Dict[str, Any]) -> Dict[str, Any]:
    """Attaches read-only report context (photo, defect class, lifecycle status) for Admin review."""
    report_id = str(req_doc.get('report_id') or '')
    rep = db_service.find_one('infrastructure_reports', {'_id': report_id}) or {}
    meta = rep.get('metadata') or {}
    img = db_service.find_one('submitted_images', {'report_id': report_id})
    image_url = f"/api/reports/images/{img['image_path']}" if img and img.get('image_path') else None

    live_status = InfrastructureReport.normalize_lifecycle_status(rep.get('status')) if rep else req_doc.get('report_status_at_request', 'Received')
    live_values = extract_current_correctable_values(rep) if rep else (req_doc.get('original_values') or {})

    enriched = dict(req_doc)
    enriched['request_id'] = str(req_doc.get('request_id') or req_doc.get('_id'))
    enriched['report_context'] = {
        'report_id': report_id,
        'display_id': req_doc.get('display_id') or rep.get('display_id') or meta.get('display_id') or f"REP-{report_id[-4:].upper()}",
        'lifecycle_status': live_status,
        'asset_type': meta.get('asset_type') or 'Road / Pavement',
        'defect_class': meta.get('defect_class') or 'Pavement Distress',
        'relative_severity': meta.get('relative_severity') or 'Low',
        'citizen_name': req_doc.get('requested_by_name') or meta.get('submitted_by_name') or 'Citizen Reporter',
        'date_submitted': rep.get('date_submitted'),
        'image_url': image_url,
    }
    enriched['live_current_values'] = live_values
    enriched['field_labels'] = FIELD_LABELS
    return enriched


def _atomic_claim_pending(request_id: str, update_fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Atomically transitions a correction request from Pending -> Approved/Rejected.
    Returns the pre-update document if claimed, or None if already decided/missing.
    """
    if not db_service.use_mock and db_service.db is not None:
        return db_service.db[CORRECTION_COLLECTION].find_one_and_update(
            {'_id': request_id, 'status': STATUS_PENDING},
            {'$set': update_fields},
        )
    with _MOCK_DECISION_LOCK:
        existing = db_service.find_one(CORRECTION_COLLECTION, {'_id': request_id})
        if not existing or existing.get('status') != STATUS_PENDING:
            return None
        db_service.update_one(CORRECTION_COLLECTION, {'_id': request_id}, update_fields)
        return existing


def decide_correction_request(
    request_id: str,
    decision: str,
    admin_user: Dict[str, Any],
    rejection_reason: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """
    Processes an Administrator's Approve or Reject decision with concurrency-safe
    validation, stale-state checks, immutable audit history, and Citizen notification.
    """
    decision_norm = str(decision or '').strip().lower()
    if decision_norm not in ('approve', 'approved', 'reject', 'rejected'):
        return False, {'error': "Decision must be 'approve' or 'reject'."}, 400

    is_approve = decision_norm in ('approve', 'approved')
    reason_clean = str(rejection_reason or '').strip()
    if not is_approve and len(reason_clean) < 5:
        return False, {'error': "A rejection explanation (at least 5 characters) is required when rejecting a correction request."}, 400

    existing = db_service.find_one(CORRECTION_COLLECTION, {'_id': request_id})
    if not existing:
        return False, {'error': 'Correction request not found.'}, 404
    if existing.get('status') != STATUS_PENDING:
        return False, {
            'error': f"This correction request has already been {existing.get('status', 'processed').lower()}."
        }, 409

    report_id = str(existing.get('report_id') or '')
    live_report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not live_report:
        return False, {'error': 'Original infrastructure report no longer exists.'}, 404

    now_iso = datetime.now(timezone.utc).isoformat()
    admin_id = str(admin_user.get('_id') or admin_user.get('user_id'))
    admin_name = admin_user.get('name') or 'System Administrator'
    meta = dict(live_report.get('metadata') or {})
    display_id = existing.get('display_id') or live_report.get('display_id') or meta.get('display_id') or f"REP-{report_id[-4:].upper()}"
    changed_fields = list(existing.get('changed_fields') or [])
    original_vals = dict(existing.get('original_values') or {})
    proposed_vals = dict(existing.get('proposed_values') or {})

    if is_approve:
        # Re-check stale report state & geographic safety against LIVE report status
        live_status = InfrastructureReport.normalize_lifecycle_status(live_report.get('status'))
        live_vals = extract_current_correctable_values(live_report)
        has_coord_change = 'latitude' in changed_fields or 'longitude' in changed_fields
        geo_ok, geo_err, _ = check_geographic_safety(
            live_status,
            live_vals['latitude'],
            live_vals['longitude'],
            proposed_vals.get('latitude') if has_coord_change else live_vals['latitude'],
            proposed_vals.get('longitude') if has_coord_change else live_vals['longitude'],
        )
        if not geo_ok:
            return False, {'error': f"Cannot approve stale/unsafe correction: {geo_err}"}, 409

        # Ensure report's original fields haven't drifted since request creation
        for f in changed_fields:
            if f in ('latitude', 'longitude'):
                o_v, l_v = original_vals.get(f), live_vals.get(f)
                if (o_v is None) != (l_v is None) or (o_v is not None and l_v is not None and abs(float(o_v) - float(l_v)) > 1e-5):
                    return False, {
                        'error': "The report's coordinates changed after this correction request was submitted. Reject this stale request or ask the Citizen to submit a fresh request."
                    }, 409
            else:
                if str(original_vals.get(f) or '') != str(live_vals.get(f) or ''):
                    return False, {
                        'error': f"The report's '{FIELD_LABELS.get(f, f)}' changed after this request was submitted. Please review against current values."
                    }, 409

        approved_values = {f: proposed_vals.get(f) for f in changed_fields}

        claimed = _atomic_claim_pending(request_id, {
            'status': STATUS_APPROVED,
            'decision': STATUS_APPROVED,
            'approved_values': approved_values,
            'reviewed_by_id': admin_id,
            'reviewed_by_name': admin_name,
            'decided_at': now_iso,
        })
        if not claimed:
            return False, {'error': 'This correction request was already decided by another administrator.'}, 409

        # Apply ONLY allowlisted approved fields to the report + immutable audit trail
        correction_history = list(meta.get('correction_history') or [])
        audit_entry = {
            'request_id': request_id,
            'report_id': report_id,
            'decision': STATUS_APPROVED,
            'changed_fields': changed_fields,
            'original_values': {f: original_vals.get(f) for f in changed_fields},
            'proposed_values': {f: proposed_vals.get(f) for f in changed_fields},
            'approved_values': approved_values,
            'citizen_id': existing.get('requested_by_id'),
            'citizen_name': existing.get('requested_by_name'),
            'reason': existing.get('reason'),
            'reviewed_by_id': admin_id,
            'reviewed_by_name': admin_name,
            'requested_at': existing.get('created_at'),
            'decided_at': now_iso,
        }
        correction_history.append(audit_entry)

        meta['correction_history'] = correction_history
        meta['last_corrected_at'] = now_iso

        report_updates: Dict[str, Any] = {}
        if 'location_name' in changed_fields:
            meta['location_name'] = approved_values['location_name']
        if 'landmark' in changed_fields:
            meta['landmark'] = approved_values['landmark']
        if 'description' in changed_fields:
            report_updates['description'] = approved_values['description']
        if 'latitude' in changed_fields:
            report_updates['latitude'] = float(approved_values['latitude'])
            meta['latitude'] = float(approved_values['latitude'])
        if 'longitude' in changed_fields:
            report_updates['longitude'] = float(approved_values['longitude'])
            meta['longitude'] = float(approved_values['longitude'])
        report_updates['metadata'] = meta

        db_service.update_one('infrastructure_reports', {'_id': report_id}, report_updates)

        # Keep linked asset record synchronized if coordinates or location changed
        asset_id = live_report.get('asset_id')
        if asset_id and (has_coord_change or 'location_name' in changed_fields):
            asset_updates: Dict[str, Any] = {}
            if 'location_name' in changed_fields:
                asset_updates['location'] = approved_values['location_name']
            if has_coord_change:
                new_lat = approved_values.get('latitude', live_vals['latitude'])
                new_lng = approved_values.get('longitude', live_vals['longitude'])
                if new_lat is not None and new_lng is not None:
                    asset_updates['coordinates'] = {'lat': float(new_lat), 'lng': float(new_lng)}
            if asset_updates:
                try:
                    db_service.update_one('infrastructure_assets', {'_id': asset_id}, asset_updates)
                except Exception:
                    pass

        changed_labels = ', '.join(FIELD_LABELS.get(f, f) for f in changed_fields)
        notification_service.create_notification(
            user_id=existing.get('requested_by_id'),
            report_id=report_id,
            event_type='correction_approved',
            title='Report Correction Approved',
            message=(
                f"Your requested correction for {display_id} ({changed_labels}) was approved by "
                f"{admin_name}. The updated report details are now live across InfraVision."
            ),
            metadata={'request_id': request_id, 'status': STATUS_APPROVED, 'display_id': display_id},
        )

        updated_req = db_service.find_one(CORRECTION_COLLECTION, {'_id': request_id})
        return True, {
            'message': f"Correction request approved and applied to {display_id}.",
            'correction_request': enrich_correction_request(updated_req),
        }, 200

    # Reject branch
    claimed = _atomic_claim_pending(request_id, {
        'status': STATUS_REJECTED,
        'decision': STATUS_REJECTED,
        'rejection_reason': reason_clean,
        'reviewed_by_id': admin_id,
        'reviewed_by_name': admin_name,
        'decided_at': now_iso,
    })
    if not claimed:
        return False, {'error': 'This correction request was already decided by another administrator.'}, 409

    # Record rejection in report's correction_history while leaving report fields untouched
    correction_history = list(meta.get('correction_history') or [])
    correction_history.append({
        'request_id': request_id,
        'report_id': report_id,
        'decision': STATUS_REJECTED,
        'changed_fields': changed_fields,
        'original_values': {f: original_vals.get(f) for f in changed_fields},
        'proposed_values': {f: proposed_vals.get(f) for f in changed_fields},
        'approved_values': None,
        'citizen_id': existing.get('requested_by_id'),
        'citizen_name': existing.get('requested_by_name'),
        'reason': existing.get('reason'),
        'rejection_reason': reason_clean,
        'reviewed_by_id': admin_id,
        'reviewed_by_name': admin_name,
        'requested_at': existing.get('created_at'),
        'decided_at': now_iso,
    })
    meta['correction_history'] = correction_history
    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
    })

    notification_service.create_notification(
        user_id=existing.get('requested_by_id'),
        report_id=report_id,
        event_type='correction_rejected',
        title='Report Correction Not Approved',
        message=(
            f"Your correction request for {display_id} was not approved. "
            f"Administrator explanation: {reason_clean}"
        ),
        metadata={
            'request_id': request_id,
            'status': STATUS_REJECTED,
            'rejection_reason': reason_clean,
            'display_id': display_id,
        },
    )

    updated_req = db_service.find_one(CORRECTION_COLLECTION, {'_id': request_id})
    return True, {
        'message': f"Correction request rejected. Original report {display_id} remains unchanged.",
        'correction_request': enrich_correction_request(updated_req),
    }, 200
