from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from ..models.user import User
from ..services.database import db_service
from ..utils.auth_helpers import role_required

admin_bp = Blueprint('admin', __name__, url_prefix='/api/admin')

@admin_bp.route('/users', methods=['GET'])
@role_required('admin')
def list_users(current_user):
    """
    FR-10: System Administrator user management.
    Lists registered users with optional role and verification status filters.
    """
    role_filter = request.args.get('role')
    status_filter = request.args.get('verification_status')
    
    query = {}
    if role_filter:
        query['role'] = role_filter
    if status_filter:
        query['verification_status'] = status_filter

    users = db_service.find('users', query)
    sanitized = [User.from_dict(u).to_dict() for u in users]
    return jsonify({'users': sanitized, 'count': len(sanitized)}), 200

from ..services.notification_service import notification_service

@admin_bp.route('/users/<user_id>/verify', methods=['PUT'])
@role_required('admin')
def verify_professional_user(current_user, user_id):
    """
    FR-10: Administrator verification of professional engineer or inspector accounts.
    Verification statuses: 'verified', 'rejected', 'pending'.
    Saves rejection reason, notes, audit metadata, and dispatches applicant notification.
    """
    data = request.get_json() or {}
    new_status = data.get('status', 'verified')
    if new_status not in ['verified', 'rejected', 'pending']:
        return jsonify({'error': 'Invalid verification status. Permitted: verified, rejected, pending.'}), 400

    target = db_service.find_one('users', {'_id': user_id})
    if not target:
        target = db_service.find_one('users', {'user_id': user_id})
    if not target:
        return jsonify({'error': 'User not found.'}), 404

    target_id = str(target['_id'])
    now_iso = datetime.now(timezone.utc).isoformat()
    admin_id = str(current_user.get('_id') or current_user.get('user_id') or 'admin')
    admin_name = current_user.get('name', 'System Administrator')
    ebk_number = target.get('professional_reg_no') or target.get('ebk_reg_no') or ''

    if new_status == 'rejected':
        rejection_reason = data.get('rejection_reason', '').strip() or 'Unable to verify submitted EBK registration'
        rejection_notes = data.get('rejection_notes', '').strip()
        rejection_history = list(target.get('rejection_history') or [])
        rejection_history.append({
            'reason': rejection_reason,
            'notes': rejection_notes,
            'rejected_at': now_iso,
            'rejected_by': admin_id,
            'rejected_by_name': admin_name,
            'ebk_reg_no': ebk_number,
            'engineering_category': target.get('engineering_category') or ''
        })

        update_fields = {
            'verification_status': 'rejected',
            'rejection_reason': rejection_reason,
            'rejection_notes': rejection_notes,
            'rejected_at': now_iso,
            'rejected_by': admin_id,
            'rejected_by_name': admin_name,
            'rejection_history': rejection_history
        }
        db_service.update_one('users', {'_id': target['_id']}, update_fields)

        # Operational notification to the applicant
        msg_body = (
            f"We were unable to verify your submitted professional registration.\n\n"
            f"Reason:\n{rejection_reason}.\n\n"
        )
        if rejection_notes:
            msg_body += f"Supplementary Note:\n{rejection_notes}\n\n"
        msg_body += "Please review your Engineer registration details and submit the correct information."

        notification_service.create_notification(
            user_id=target_id,
            report_id=None,
            event_type='engineer_verification_decision',
            title="Engineer verification requires attention",
            message=msg_body,
            metadata={'status': 'rejected', 'reason': rejection_reason, 'ebk_reg_no': ebk_number, 'rejected_by': admin_id}
        )

        return jsonify({
            'message': "Engineer application rejected and applicant notified.",
            'user_id': target_id,
            'verification_status': 'rejected',
            'rejection_reason': rejection_reason,
            'rejected_by': admin_id,
            'rejected_by_name': admin_name,
            'rejected_at': now_iso,
            'ebk_reg_no': ebk_number
        }), 200

    elif new_status == 'verified':
        current_status = str(target.get('verification_status') or 'pending').strip().lower()
        if current_status == 'verified':
            return jsonify({'error': 'Engineer account is already verified.'}), 409
        if current_status != 'pending':
            return jsonify({
                'error': 'Cannot verify a rejected Engineer application until the applicant corrects and explicitly resubmits their registration details.'
            }), 409

        # Check whether another verified engineer already holds the same normalized EBK number
        if ebk_number:
            norm_ebk = ebk_number.strip().upper()
            for other in db_service.find('users', {'role': 'engineer', 'verification_status': 'verified'}):
                other_id = str(other.get('_id') or other.get('user_id') or '')
                other_ebk = str(other.get('professional_reg_no') or other.get('ebk_reg_no') or '').strip().upper()
                if other_id != target_id and other_ebk and other_ebk == norm_ebk:
                    return jsonify({
                        'error': f"EBK registration number '{norm_ebk}' is already verified on another Engineer account. Resolve the credential conflict manually before approving."
                    }), 409

        update_fields = {
            'verification_status': 'verified',
            'verified_at': now_iso,
            'verified_by': admin_id,
            'verified_by_name': admin_name,
            'ebk_reg_no': ebk_number,
            'ebk_manual_check_recorded': True
        }
        db_service.update_one('users', {'_id': target['_id']}, update_fields)

        notification_service.create_notification(
            user_id=target_id,
            report_id=None,
            event_type='engineer_verification_decision',
            title="Engineer Account Verified",
            message="Your professional engineer credentials have been verified by the administrator. You now have full access to defect assessment, validation, and safety advisory tools.",
            metadata={'status': 'verified', 'ebk_reg_no': ebk_number, 'verified_by': admin_id}
        )

        return jsonify({
            'message': f"Professional account verified successfully.",
            'user_id': target_id,
            'verification_status': 'verified',
            'verified_by': admin_id,
            'verified_by_name': admin_name,
            'verified_at': now_iso,
            'ebk_reg_no': ebk_number
        }), 200

    else:
        db_service.update_one('users', {'_id': target['_id']}, {'verification_status': 'pending'})
        return jsonify({
            'message': f"Professional account reset to pending status.",
            'user_id': target_id,
            'verification_status': 'pending'
        }), 200

@admin_bp.route('/notifications/send', methods=['POST'])
@role_required('admin')
def send_admin_notice(current_user):
    """
    FR-10 / Section T: Admin Operational Notice.
    - Targeted account notice: send to ONE user (e.g., credential issue, account reminder)
    - System announcement: send to active users (broadcast)
    """
    data = request.get_json() or {}
    mode = data.get('type', 'targeted').strip().lower()
    category = data.get('category', 'Administrative Notice').strip()
    title = data.get('title', '').strip() or f"InfraVision Notice: {category}"
    message = data.get('message', '').strip()

    if not message:
        return jsonify({'error': 'Message content is required.'}), 400

    admin_id = str(current_user.get('_id') or current_user.get('user_id') or 'admin')

    if mode == 'broadcast':
        audience = data.get('audience', 'all')
        count = notification_service.broadcast_notification(
            audience=audience,
            title=title,
            message=message,
            sender_id=admin_id,
            event_type='system_announcement',
            metadata={'category': category, 'broadcast': True}
        )
        return jsonify({
            'message': f'System announcement broadcast successfully to {count} users.',
            'recipients_count': count
        }), 200
    else:
        target_user_id = data.get('target_user_id')
        if not target_user_id:
            return jsonify({'error': 'Target user ID is required for targeted notice.'}), 400

        target = db_service.find_one('users', {'_id': target_user_id})
        if not target:
            target = db_service.find_one('users', {'user_id': target_user_id})
        if not target:
            return jsonify({'error': 'Target user not found.'}), 404

        actual_id = str(target.get('_id') or target.get('user_id'))
        doc = notification_service.create_notification(
            user_id=actual_id,
            report_id=None,
            event_type='admin_notice',
            title=title,
            message=message,
            metadata={'category': category, 'sender_id': admin_id}
        )
        return jsonify({
            'message': f"Targeted notice sent to {target.get('email', actual_id)}.",
            'notification': doc
        }), 200

@admin_bp.route('/stats', methods=['GET'])
@role_required('admin')
def get_system_stats(current_user):
    """Provides system-level oversight statistics for administrator."""
    all_users = db_service.find('users')
    all_reports = db_service.find('infrastructure_reports')
    all_reviews = db_service.find('professional_reviews')

    pending_engineers = sum(1 for u in all_users if u.get('role') == 'engineer' and u.get('verification_status') == 'pending')
    verified_engineers = sum(1 for u in all_users if u.get('role') == 'engineer' and u.get('verification_status') == 'verified')
    total_citizens = sum(1 for u in all_users if u.get('role') == 'citizen')
    active_users = sum(1 for u in all_users if u.get('is_active', True) and u.get('verification_status', 'verified') == 'verified')

    return jsonify({
        'total_users': len(all_users),
        'citizens_count': total_citizens,
        'pending_engineer_verifications': pending_engineers,
        'verified_engineers_count': verified_engineers,
        'active_users_count': active_users,
        'total_defect_reports': len(all_reports),
        'total_professional_reviews': len(all_reviews)
    }), 200

@admin_bp.route('/dashboard', methods=['GET'])
@role_required('admin')
def get_admin_dashboard(current_user):
    """
    Cohesive Admin Dashboard providing high-level governance and system oversight:
    - User distribution (citizens, engineers, admins) & active status
    - Pending professional Engineer verification queue with direct actions
    - Report activity (total, open, verified, resolved) & resolution rate
    - Governance analytics (location hotspot distribution, asset types, defect trends)
    - Operational health indicators (API, MongoDB, AI SavedModel, Email/OTP, Google Auth, Google Maps)
    """
    from flask import current_app
    from ..services.inference import inference_service
    from ..services.email_service import email_service
    from ..models.report import InfrastructureReport

    all_users = db_service.find('users')
    all_reports = db_service.find('infrastructure_reports')
    all_reviews = db_service.find('professional_reviews')

    # 1. Users Summary
    total_users = len(all_users)
    citizens_count = sum(1 for u in all_users if u.get('role') == 'citizen')
    engineers_count = sum(1 for u in all_users if u.get('role') == 'engineer')
    admins_count = sum(1 for u in all_users if u.get('role') == 'admin')
    active_users = sum(1 for u in all_users if u.get('verification_status') != 'rejected')

    pending_engineer_list = []
    for u in all_users:
        if u.get('role') == 'engineer' and u.get('verification_status') == 'pending':
            pending_engineer_list.append({
                'user_id': str(u.get('_id')),
                'name': u.get('name', 'Unknown'),
                'email': u.get('email', ''),
                'engineering_category': u.get('engineering_category', 'Graduate Engineer'),
                'professional_reg_no': u.get('professional_reg_no', 'N/A'),
                'organization': u.get('organization', 'Independent'),
                'created_at': u.get('created_at', '')
            })

    users_summary = {
        'total': total_users,
        'citizens': citizens_count,
        'engineers': engineers_count,
        'admins': admins_count,
        'active': active_users,
        'pending_verifications_count': len(pending_engineer_list),
        'pending_engineers': pending_engineer_list
    }

    # 2. Report Activity & Canonical Lifecycle Counts
    total_reports = len(all_reports)
    received_count = 0
    under_review_count = 0
    verified_count = 0
    resolved_count = 0

    reports_by_location = {}
    reports_by_asset_type = {}
    reports_by_defect = {}
    resolution_times_hours = []

    for r in all_reports:
        # Canonical status mapping
        raw_status = r.get('status', 'Received')
        canonical_status = InfrastructureReport.canonical_status(raw_status)

        if canonical_status == InfrastructureReport.STATUS_RECEIVED:
            received_count += 1
        elif canonical_status == InfrastructureReport.STATUS_UNDER_REVIEW:
            under_review_count += 1
        elif canonical_status == InfrastructureReport.STATUS_VERIFIED:
            verified_count += 1
        elif canonical_status == InfrastructureReport.STATUS_RESOLVED:
            resolved_count += 1

        # Location aggregations
        meta = r.get('metadata') or {}
        loc_name = meta.get('location_name') or r.get('location') or 'Unspecified Location'
        area_key = loc_name.split('(')[0].split(',')[0].strip()
        if area_key not in reports_by_location:
            reports_by_location[area_key] = {'corridor': area_key, 'total_defects': 0, 'critical_count': 0}
        reports_by_location[area_key]['total_defects'] += 1
        if (meta.get('relative_severity') or '').lower() == 'critical':
            reports_by_location[area_key]['critical_count'] += 1

        # Asset type breakdown
        asset_type = meta.get('asset_type') or 'Road / Pavement'
        reports_by_asset_type[asset_type] = reports_by_asset_type.get(asset_type, 0) + 1

        # Defect class breakdown
        d_class = meta.get('defect_class') or 'Crack'
        reports_by_defect[d_class] = reports_by_defect.get(d_class, 0) + 1

        # Resolution time calculation if status is resolved and status_history is present
        if canonical_status == InfrastructureReport.STATUS_RESOLVED:
            history = meta.get('status_history', [])
            if history and len(history) >= 2:
                try:
                    t_start = datetime.fromisoformat(history[0]['timestamp'])
                    t_end = datetime.fromisoformat(history[-1]['timestamp'])
                    diff_h = (t_end - t_start).total_seconds() / 3600.0
                    if diff_h >= 0:
                        resolution_times_hours.append(diff_h)
                except Exception:
                    pass

    open_reports = received_count + under_review_count
    resolution_rate = round((resolved_count / total_reports * 100), 1) if total_reports > 0 else 0.0
    avg_resolution_h = round(sum(resolution_times_hours) / len(resolution_times_hours), 1) if resolution_times_hours else 24.0

    reports_summary = {
        'total': total_reports,
        'received': received_count,
        'under_review': under_review_count,
        'verified': verified_count,
        'resolved': resolved_count,
        'open_reports': open_reports,
        'resolution_rate_percent': resolution_rate,
        'avg_resolution_hours': avg_resolution_h
    }

    # 3. Governance Analytics
    sorted_corridors = sorted(reports_by_location.values(), key=lambda x: x['total_defects'], reverse=True)[:6]

    # Engineer workload distribution
    workload_map = {}
    for rev in all_reviews:
        r_id = rev.get('reviewer_id', 'Unknown')
        workload_map[r_id] = workload_map.get(r_id, 0) + 1

    # Enrich reviewer names
    user_lookup = {str(u.get('_id')): u for u in all_users}
    engineer_workload = []
    for uid, count in workload_map.items():
        u = user_lookup.get(uid)
        engineer_workload.append({
            'name': u.get('name', f"Engineer {uid[:6]}") if u else f"Engineer {uid[:6]}",
            'organization': u.get('organization', 'KeNHA / Certified Inspector') if u else 'Independent Inspector',
            'inspections_completed': count
        })
    if not engineer_workload:
        for u in all_users:
            if u.get('role') == 'engineer' and u.get('verification_status') == 'verified':
                engineer_workload.append({
                    'name': u.get('name', 'Certified Engineer'),
                    'organization': u.get('organization', 'KeNHA / Certified Inspector'),
                    'inspections_completed': 0
                })

    governance_analytics = {
        'top_locations': sorted_corridors,
        'reports_by_asset_type': reports_by_asset_type,
        'reports_by_defect': reports_by_defect,
        'engineer_workload': engineer_workload
    }

    # 4. System Health Indicators
    google_client_id = current_app.config.get('GOOGLE_CLIENT_ID', '').strip()
    google_configured = bool(google_client_id and (google_client_id.endswith('.apps.googleusercontent.com') or len(google_client_id) > 15))
    google_live = db_service.find_one('system_state', {'_id': 'google_identity_status'})
    google_operational = bool(google_configured and google_live and google_live.get('operational') is True)

    smtp_configured = email_service.is_configured()
    smtp_healthy = False
    smtp_status_desc = "Controlled Fallback" if email_service.is_demo_mode() else "SMTP Delivery Inactive"
    if smtp_configured:
        smtp_healthy, smtp_status_desc = email_service.verify_smtp_health()

    system_health = {
        'backend_api': {
            'status': 'online',
            'version': '2.0.0',
            'framework': 'Flask 3.1 / Python 3.13'
        },
        'database': {
            'status': 'connected' if not db_service.use_mock else 'mock_fallback',
            'engine': 'MongoDB' if not db_service.use_mock else 'In-Memory Mock Store',
            'database_name': db_service.db_name
        },
        'mongodb': {
            'status': 'connected' if not db_service.use_mock else 'mock_fallback',
            'engine': 'MongoDB' if not db_service.use_mock else 'In-Memory Mock Store',
            'database_name': db_service.db_name
        },
        'ai_model': {
            'status': 'loaded' if getattr(inference_service, 'is_loaded', False) else 'offline',
            'model_name': inference_service.DEFAULT_MODEL_NAME,
            'version': inference_service.DEFAULT_MODEL_VERSION,
            'detections_supported': ['Crack', 'Pothole', 'Surface deterioration']
        },
        'email_service': {
            'configured': smtp_healthy,
            'status': 'operational' if smtp_healthy else 'fallback_configured',
            'provider': 'Gmail / SMTP Server' if smtp_healthy else 'Environment Verification Fallback'
        },
        'email_otp': {
            'status': 'operational' if smtp_healthy else 'fallback_configured',
            'configured': smtp_healthy,
            'provider': 'Gmail / SMTP Server' if smtp_healthy else 'Cryptographic OTP Generator',
            'status_desc': smtp_status_desc,
            'demo_mode_enabled': bool(current_app.config.get('ENABLE_DEMO_OTP', False)),
            'expiry_seconds': current_app.config.get('OTP_EXPIRY_SECONDS', 300),
            'cooldown_seconds': current_app.config.get('OTP_RESEND_COOLDOWN_SECONDS', 60)
        },
        'google_auth': {
            'configured': google_configured,
            'status': 'operational' if google_operational else ('configured' if google_configured else 'pending_client_id'),
            'provider': 'Google Identity Services (GIS)'
        },
        'gis_mapping': {
            'configured': True,
            'status': 'operational',
            'provider': 'Leaflet + OpenStreetMap',
            'default_center': 'Nairobi (-1.286389, 36.817223)'
        },
        'google_maps': {  # Compatibility alias
            'configured': True,
            'status': 'operational',
            'provider': 'Leaflet + OpenStreetMap'
        }
    }

    pending_corrections_count = sum(
        1 for c in db_service.find('report_correction_requests', {})
        if c.get('status') == 'Pending'
    )

    overview = {
        'total_users': total_users,
        'citizens_count': citizens_count,
        'engineers_count': engineers_count,
        'admins_count': admins_count,
        'verified_engineers_count': sum(1 for u in all_users if u.get('role') == 'engineer' and u.get('verification_status') == 'verified'),
        'pending_engineers_count': len(pending_engineer_list),
        'pending_corrections_count': pending_corrections_count
    }

    reports = {
        'total_reports': total_reports,
        'open_reports': open_reports,
        'resolution_rate_percent': resolution_rate,
        'received': received_count,
        'under_review': under_review_count,
        'verified': verified_count,
        'resolved': resolved_count,
        'pending_corrections_count': pending_corrections_count
    }

    return jsonify({
        'overview': overview,
        'reports': reports,
        'reports_by_location': sorted_corridors,
        'engineer_workload': engineer_workload,
        'users_summary': users_summary,
        'reports_summary': reports_summary,
        'governance_analytics': governance_analytics,
        'system_health': system_health
    }), 200


# ============================================================================
# ADMINISTRATOR REPORT CORRECTION GOVERNANCE ENDPOINTS
# ============================================================================
@admin_bp.route('/correction-requests', methods=['GET'])
@role_required('admin')
def list_admin_correction_requests(current_user):
    """
    Lists Citizen report correction requests for Administrator governance review.
    Supports optional ?status=Pending|Approved|Rejected|All filter.
    """
    from ..services.correction_service import (
        CORRECTION_COLLECTION,
        STATUS_PENDING,
        enrich_correction_request,
    )

    status_filter = (request.args.get('status') or 'All').strip()
    all_reqs = db_service.find(
        CORRECTION_COLLECTION,
        {},
        sort_key='created_at',
        reverse=True,
    )
    pending_count = sum(1 for r in all_reqs if r.get('status') == STATUS_PENDING)
    if status_filter and status_filter.lower() != 'all':
        filtered = [r for r in all_reqs if str(r.get('status', '')).lower() == status_filter.lower()]
    else:
        filtered = all_reqs

    enriched = [enrich_correction_request(r) for r in filtered]
    return jsonify({
        'correction_requests': enriched,
        'count': len(enriched),
        'pending_count': pending_count,
    }), 200


@admin_bp.route('/correction-requests/<request_id>/decision', methods=['POST'])
@role_required('admin')
def decide_admin_correction_request(current_user, request_id):
    """
    Exclusively allows Administrators to approve or reject a Pending Citizen
    correction request with concurrency-safe atomic state transition.
    """
    from ..services.correction_service import decide_correction_request

    data = request.get_json(silent=True) or {}
    decision = data.get('decision', '')
    rejection_reason = data.get('rejection_reason', '')

    ok, payload, status_code = decide_correction_request(
        request_id=request_id,
        decision=decision,
        admin_user=current_user,
        rejection_reason=rejection_reason,
    )
    return jsonify(payload), status_code
