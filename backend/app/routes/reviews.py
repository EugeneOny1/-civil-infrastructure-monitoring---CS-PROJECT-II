import secrets
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, jsonify
from ..models.review import ProfessionalReview
from ..models.report import InfrastructureReport
from ..services.database import db_service
from ..services.severity import severity_service
from ..utils.auth_helpers import role_required

reviews_bp = Blueprint('reviews', __name__, url_prefix='/api/reviews')

VALID_NEXT_ACTIONS = [
    'Continue monitoring',
    'On-site inspection recommended',
    'Refer to maintenance / responsible asset team',
    'Issue Safety Advisory',
    'No further action required at this stage'
]

def get_default_notebook_template(asset_type: str = 'Road / Pavement') -> dict:
    is_building = 'building' in (asset_type or '').lower()
    if is_building:
        items = [
            "Confirm reported structural / building defect type",
            "Inspect foundation / load-bearing wall condition",
            "Assess crack width, orientation and displacement",
            "Check for dampness, spalling, or reinforcement corrosion",
            "Evaluate building floor levels & vertical alignment",
            "Review occupant and public safety hazard level",
            "Determine if structural engineering evacuation/shoring required",
            "Assess drainage and stormwater impact on foundation",
            "Record recommended structural remedial action",
            "Schedule mandatory follow-up structural compliance inspection"
        ]
        title = "Building / Structural Inspection Objectives"
    else:
        items = [
            "Confirm reported defect type",
            "Inspect surrounding pavement condition",
            "Determine extent of visible distress",
            "Check for additional cracking/potholes/ravelling",
            "Review drainage/ponding evidence",
            "Assess road-user impact",
            "Determine likely maintenance priority",
            "Determine whether structural evaluation is required",
            "Record recommended remedial action",
            "Schedule follow-up inspection if necessary"
        ]
        title = "Road / Pavement Inspection Objectives"

    checklist = [
        {
            'id': f"obj_{i+1}",
            'text': text,
            'status': 'pending',
            'completed': False,
            'completed_by': None,
            'completed_at': None,
            'na_reason': ''
        }
        for i, text in enumerate(items)
    ]
    return {
        'title': title,
        'checklist': checklist,
        'note_cards': [],
        'evidence': [],
        'compliance_context': {},
        'last_updated_at': datetime.now(timezone.utc).isoformat(),
        'last_updated_by': 'System Initialization'
    }


def calculate_inspection_progress(checklist: list, asset_type: str = '') -> dict:
    """
    Computes four-phase inspection progress from persisted inspection notebook checklist.
    Phases:
      Phase 1: Initial Triage & Defect Verification (Checks 1-3)
      Phase 2: Condition & Secondary Distress Evaluation (Checks 4-5)
      Phase 3: Impact & Operational Safety Assessment (Checks 6-7)
      Phase 4: Remedial Action & Closeout Sign-off (Checks 8-10)
    Accounts for both completed checks and legitimate N/A exclusions without false completion.
    """
    if not checklist or not isinstance(checklist, list):
        return {
            'phases_completed': 0,
            'total_phases': 4,
            'current_phase': 1,
            'current_phase_name': 'Triage & Verification',
            'completed_items': 0,
            'total_items': 10,
            'summary': '0/10 checks completed',
            'percent': 0,
            'quarters': 0
        }

    total = len(checklist)
    completed_items = 0

    def is_item_done(it):
        if not isinstance(it, dict):
            return False
        return bool(it.get('completed') or it.get('checked') or it.get('is_na') or 
                    it.get('status') in ('completed', 'na', 'not_applicable'))

    for item in checklist:
        if is_item_done(item):
            completed_items += 1

    phase_defs = [
        (0, 3, 'Triage & Verification'),
        (3, 5, 'Condition Evaluation'),
        (5, 7, 'Safety & Priority'),
        (7, total, 'Remedial Sign-off')
    ]

    phases_done = 0
    for start, end, name in phase_defs:
        phase_slice = checklist[start:end]
        if phase_slice and all(is_item_done(it) for it in phase_slice):
            phases_done += 1

    phase_names = [
        'Triage & Verification',
        'Condition Evaluation',
        'Safety & Priority',
        'Remedial Sign-off'
    ]

    current_phase = min(phases_done + 1, 4)
    current_name = phase_names[current_phase - 1]
    percent = int(round((completed_items / total) * 100)) if total > 0 else 0

    return {
        'phases_completed': phases_done,
        'total_phases': 4,
        'current_phase': current_phase,
        'current_phase_name': current_name,
        'completed_items': completed_items,
        'total_items': total,
        'summary': f"{completed_items}/{total} checks completed",
        'percent': percent,
        'quarters': phases_done
    }

@reviews_bp.route('/<assessment_id>', methods=['POST'])
@role_required('engineer', 'admin')
def submit_review(current_user, assessment_id):
    """
    FR-06: Engineer Defect Review & Assessment Validation.
    Allows verified civil engineers/inspectors to review, validate, or override
    automated AI detection and relative visual severity, adding professional review notes
    and next action recommendations.
    """
    data = request.get_json() or {}
    decision = data.get('decision', ProfessionalReview.DECISION_CONFIRMED)
    comments = data.get('comments', '').strip()
    override_details = data.get('override_details', {})
    next_action = data.get('next_action', '').strip()
    follow_up_date = data.get('follow_up_date', '').strip()

    if decision not in [ProfessionalReview.DECISION_CONFIRMED, ProfessionalReview.DECISION_OVERRIDDEN]:
        return jsonify({'error': 'Invalid decision. Must be Confirmed or Overridden.'}), 400

    if next_action and next_action not in VALID_NEXT_ACTIONS:
        return jsonify({'error': f"Invalid next action. Permitted options: {', '.join(VALID_NEXT_ACTIONS)}"}), 400

    reviewer_id = str(current_user.get('_id') or current_user.get('user_id'))

    # Verify assessment exists
    assessment = db_service.find_one('ai_assessments', {'_id': assessment_id})
    if not assessment:
        return jsonify({'error': 'AIAssessment record not found.'}), 404

    # Enforce read-only mode for resolved reports
    image = db_service.find_one('submitted_images', {'_id': assessment.get('image_id')})
    if image:
        report_id = image.get('report_id')
        rep = db_service.find_one('infrastructure_reports', {'_id': report_id})
        if rep and InfrastructureReport.canonical_status(rep.get('status')) == InfrastructureReport.STATUS_RESOLVED:
            return jsonify({'error': 'This defect report has already completed professional review and resolution and is in read-only mode.'}), 400

    # Create or update ProfessionalReview record
    existing_review = db_service.find_one('professional_reviews', {'assessment_id': assessment_id})
    if existing_review:
        db_service.update_one('professional_reviews', {'_id': existing_review['_id']}, {
            'decision': decision,
            'comments': comments,
            'override_details': override_details,
            'reviewer_id': reviewer_id,
            'review_date': datetime.utcnow().isoformat()
        })
        review_id = existing_review['_id']
    else:
        review = ProfessionalReview(
            assessment_id=assessment_id,
            reviewer_id=reviewer_id,
            decision=decision,
            comments=comments or 'Concur with automated AI defect assessment.',
            override_details=override_details
        )
        review_id = db_service.insert('professional_reviews', review.to_dict())

    # Update associated infrastructure report status and audit trail
    now_iso = datetime.now(timezone.utc).isoformat()
    image = db_service.find_one('submitted_images', {'_id': assessment.get('image_id')})
    if image:
        report_id = image.get('report_id')
        rep = db_service.find_one('infrastructure_reports', {'_id': report_id})
        if rep:
            meta = rep.get('metadata') or {}
            submitter_id = str(rep.get('user_id') or meta.get('submitted_by_id') or '')
            is_self_review = bool(submitter_id and submitter_id == reviewer_id)
            reviewer_name = current_user.get('name', 'Civil Engineer')

            # Engineer Ownership & Accountability (Section 28)
            if not meta.get('original_verifying_engineer'):
                meta['original_verifying_engineer'] = {
                    'user_id': reviewer_id,
                    'name': reviewer_name,
                    'email': current_user.get('email', ''),
                    'verified_at': now_iso
                }
            if not meta.get('current_lead_engineer'):
                meta['current_lead_engineer'] = {
                    'user_id': reviewer_id,
                    'name': reviewer_name,
                    'email': current_user.get('email', ''),
                    'assigned_at': now_iso
                }
            meta['lead_engineer'] = meta.get('current_lead_engineer')
            if 'collaborators' not in meta:
                meta['collaborators'] = []
            if not meta.get('inspection_notebook') or not meta['inspection_notebook'].get('checklist'):
                meta['inspection_notebook'] = get_default_notebook_template(rep.get('asset_type') or meta.get('asset_type'))

            meta['assigned_engineer_id'] = reviewer_id
            meta['assigned_engineer_name'] = reviewer_name
            meta['assigned_engineer_email'] = current_user.get('email', '')
            meta['assigned_at'] = now_iso

            history = meta.get('status_history', [])
            note_prefix = "Engineer (Self-submitted inspection)" if is_self_review else "Engineer"
            action_log = f" [Next Action: {next_action}]" if next_action else ""
            history.append({
                'status': InfrastructureReport.STATUS_VERIFIED,
                'timestamp': now_iso,
                'updated_by': f"{reviewer_name} (Reviewer)",
                'submitter_id': submitter_id,
                'reviewer_id': reviewer_id,
                'is_self_review': is_self_review,
                'next_action': next_action,
                'follow_up_date': follow_up_date if next_action == 'On-site inspection recommended' else '',
                'note': f"{note_prefix} {decision}: {comments or 'Concurred with automated assessment.'}{action_log}"
            })
            meta['status_history'] = history
            meta['engineer_decision'] = decision
            meta['engineer_notes'] = comments
            meta['submitted_by_id'] = submitter_id
            meta['reviewer_id'] = reviewer_id
            meta['reviewed_by'] = reviewer_name
            meta['reviewed_at'] = now_iso
            meta['is_self_review'] = is_self_review
            meta['requires_engineer_review'] = False
            if next_action:
                meta['next_action'] = next_action
            if follow_up_date and next_action == 'On-site inspection recommended':
                meta['follow_up_date'] = follow_up_date

            meta['engineer_assessment'] = {
                'decision': decision,
                'override_details': override_details,
                'comments': comments,
                'next_action': next_action,
                'follow_up_date': follow_up_date if next_action == 'On-site inspection recommended' else '',
                'reviewer_id': reviewer_id,
                'reviewer_name': reviewer_name,
                'reviewed_at': now_iso
            }

            previous_status = rep.get('status', '')
            db_service.update_one('infrastructure_reports', {'_id': report_id}, {
                'status': InfrastructureReport.STATUS_VERIFIED,
                'metadata': meta
            })

            # Citizen feedback notification on persisted transition to Verified
            if submitter_id:
                from ..services.notification_service import notification_service
                notification_service.notify_citizen_report_status(
                    submitter_id=submitter_id,
                    report_id=report_id,
                    previous_status=previous_status,
                    new_status=InfrastructureReport.STATUS_VERIFIED,
                    decision=decision,
                    override_details=override_details if decision == ProfessionalReview.DECISION_OVERRIDDEN else None,
                    original_class=assessment.get('defect_class', 'Defect'),
                    original_severity=assessment.get('relative_severity', 'Low'),
                    notes=comments,
                    next_action=next_action,
                    follow_up_date=follow_up_date,
                )

    return jsonify({
        'message': 'Engineer review and assessment validation submitted successfully.',
        'review_id': review_id,
        'decision': decision,
        'next_action': next_action,
        'follow_up_date': follow_up_date,
        'status': InfrastructureReport.STATUS_VERIFIED
    }), 200

@reviews_bp.route('/report/<report_id>', methods=['POST'])
@role_required('engineer', 'admin')
def review_by_report(current_user, report_id):
    """
    Direct Engineer Defect Review and Sign-off by Report ID.
    Transitions lifecycle status (Under Review -> Verified -> Resolved)
    and records engineer evaluation notes.
    """
    data = request.get_json() or {}
    decision = data.get('decision', 'Confirmed')
    target_status = data.get('target_status', InfrastructureReport.STATUS_VERIFIED)
    notes = data.get('notes', data.get('comments', '')).strip()
    next_action = data.get('next_action', '').strip()
    follow_up_date = data.get('follow_up_date', '').strip()
    reviewer_id = str(current_user.get('_id') or current_user.get('user_id'))
    reviewer_name = current_user.get('name', 'Civil Engineer')

    if next_action and next_action not in VALID_NEXT_ACTIONS:
        return jsonify({'error': f"Invalid next action. Permitted options: {', '.join(VALID_NEXT_ACTIONS)}"}), 400

    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Infrastructure report not found.'}), 404

    current_status = InfrastructureReport.canonical_status(report.get('status', 'Received'))
    target_status = InfrastructureReport.canonical_status(target_status)

    if current_status == InfrastructureReport.STATUS_RESOLVED and current_user.get('role') != 'admin':
        return jsonify({'error': 'This defect report has already completed professional review and resolution and is in read-only mode.'}), 400

    if current_user.get('role') != 'admin' and not InfrastructureReport.can_transition(current_status, target_status):
        return jsonify({'error': f"Transition from '{current_status}' to '{target_status}' is not permitted. Permitted forward lifecycle: Received -> Verified -> Under Review -> Resolved."}), 400

    now_iso = datetime.now(timezone.utc).isoformat()
    meta = report.get('metadata') or {}
    submitter_id = str(report.get('user_id') or meta.get('submitted_by_id') or '')
    is_self_review = bool(submitter_id and submitter_id == reviewer_id)

    # Resolution Guard when target is Resolved
    if target_status == InfrastructureReport.STATUS_RESOLVED:
        current_lead = meta.get('current_lead_engineer') or {}
        lead_id = str(current_lead.get('user_id') or meta.get('assigned_engineer_id') or '')
        if current_user.get('role') != 'admin' and lead_id and lead_id != reviewer_id:
            lead_name = current_lead.get('name') or meta.get('assigned_engineer_name', 'Lead Engineer')
            return jsonify({'error': f"Only the assigned Lead Engineer ({lead_name}) or an administrator can resolve this case."}), 403

        notebook = meta.get('inspection_notebook') or report.get('inspection_notebook') or {}
        checklist = notebook.get('checklist') or []
        incomplete_items = []
        for item in checklist:
            if isinstance(item, dict):
                st = item.get('status', 'pending')
                if st == 'pending' and not item.get('completed', False):
                    incomplete_items.append(item.get('text', 'Incomplete objective'))
                elif st == 'not_applicable' or item.get('is_na'):
                    if not str(item.get('na_reason', '')).strip():
                        incomplete_items.append(f"{item.get('text', 'Item')}: Missing N/A rationale")
        if incomplete_items:
            return jsonify({
                'error': f"Cannot resolve case: All inspection objectives must be completed or marked N/A with a documented reason. Pending/unjustified: {', '.join(incomplete_items[:3])}{'...' if len(incomplete_items) > 3 else ''}"
            }), 400

        if not notes and not notebook.get('summary_notes') and not notebook.get('note_cards'):
            return jsonify({
                'error': 'Cannot resolve case: A professional closure summary or engineering resolution note is required.'
            }), 400

    # Engineer Ownership & Accountability (Section 28)
    if target_status == InfrastructureReport.STATUS_VERIFIED:
        if not meta.get('original_verifying_engineer'):
            meta['original_verifying_engineer'] = {
                'user_id': reviewer_id,
                'name': reviewer_name,
                'email': current_user.get('email', ''),
                'verified_at': now_iso
            }
        if not meta.get('current_lead_engineer'):
            meta['current_lead_engineer'] = {
                'user_id': reviewer_id,
                'name': reviewer_name,
                'email': current_user.get('email', ''),
                'assigned_at': now_iso
            }
        if 'collaborators' not in meta:
            meta['collaborators'] = []
        if not meta.get('inspection_notebook') or not meta['inspection_notebook'].get('checklist'):
            meta['inspection_notebook'] = get_default_notebook_template(report.get('asset_type') or meta.get('asset_type'))

    if not meta.get('assigned_engineer_id'):
        meta['assigned_engineer_id'] = reviewer_id
        meta['assigned_engineer_name'] = reviewer_name
        meta['assigned_engineer_email'] = current_user.get('email', '')
        meta['assigned_at'] = now_iso

    history = meta.get('status_history', [])
    note_prefix = "Review (Self-submitted report)" if is_self_review else "Review"
    action_log = f" [Next Action: {next_action}]" if next_action else ""
    history.append({
        'status': target_status,
        'timestamp': now_iso,
        'updated_by': f"{reviewer_name} (Reviewer)",
        'submitter_id': submitter_id,
        'reviewer_id': reviewer_id,
        'is_self_review': is_self_review,
        'next_action': next_action,
        'follow_up_date': follow_up_date if next_action == 'On-site inspection recommended' else '',
        'note': f"{note_prefix} {decision}: {notes or 'Status updated by reviewing engineer.'}{action_log}"
    })
    meta['status_history'] = history
    meta['engineer_decision'] = decision
    meta['engineer_notes'] = notes
    meta['submitted_by_id'] = submitter_id
    meta['reviewer_id'] = reviewer_id
    meta['reviewed_by'] = reviewer_name
    meta['reviewed_at'] = now_iso
    meta['is_self_review'] = is_self_review
    override_details = data.get('override_details', {})
    if target_status in [InfrastructureReport.STATUS_VERIFIED, InfrastructureReport.STATUS_RESOLVED]:
        meta['requires_engineer_review'] = False

    if next_action:
        meta['next_action'] = next_action
    if follow_up_date and next_action == 'On-site inspection recommended':
        meta['follow_up_date'] = follow_up_date

    meta['engineer_assessment'] = {
        'decision': decision,
        'override_details': override_details,
        'notes': notes,
        'next_action': next_action,
        'follow_up_date': follow_up_date if next_action == 'On-site inspection recommended' else '',
        'reviewer_id': reviewer_id,
        'reviewer_name': reviewer_name,
        'reviewed_at': now_iso
    }

    # Automatically mark associated safety advisory inactive when report is Resolved
    if target_status == InfrastructureReport.STATUS_RESOLVED:
        meta['resolved_at'] = now_iso
        db_service.update_many('safety_advisories', {'report_id': report_id}, {
            'status': 'inactive',
            'closed_at': now_iso,
            'closed_reason': 'Report marked Resolved'
        })
        if 'safety_advisory' in meta and isinstance(meta['safety_advisory'], dict):
            meta['safety_advisory']['status'] = 'inactive'
            meta['safety_advisory']['closed_at'] = now_iso

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'status': target_status,
        'metadata': meta
    })

    # Dispatch deduplicated citizen notification on persisted lifecycle transition
    if submitter_id:
        from ..services.notification_service import notification_service
        notification_service.notify_citizen_report_status(
            submitter_id=submitter_id,
            report_id=report_id,
            previous_status=current_status,
            new_status=target_status,
            decision=decision,
            override_details=override_details if decision == 'Overridden' else None,
            original_class=meta.get('defect_class', 'Defect'),
            original_severity=meta.get('relative_severity', 'Low'),
            notes=notes,
            next_action=next_action,
            follow_up_date=follow_up_date,
        )

    return jsonify({
        'message': f"Report successfully transitioned to '{target_status}'.",
        'report_id': report_id,
        'previous_status': current_status,
        'status': target_status,
        'engineer_decision': decision,
        'next_action': next_action,
        'follow_up_date': follow_up_date,
        'updated_at': now_iso
    }), 200

VALID_CLOSURE_OUTCOMES = {
    'no_visible_defect': 'No visible defect identified',
    'unsuitable_image': 'Image unsuitable for reliable assessment',
    'duplicate_or_invalid': 'Duplicate or invalid report',
}


@reviews_bp.route('/report/<report_id>/professional-closure', methods=['POST'])
@role_required('engineer', 'admin')
def professional_closure(current_user, report_id):
    """
    Allows a verified Engineer or Administrator to professionally close a report where
    no visible defect is identified, the image is unsuitable for assessment, or the report
    is a duplicate/invalid submission. Preserves original AI telemetry and applies the
    existing Resolved lifecycle & 7-day operational map retention policy.
    """
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Infrastructure report not found.'}), 404

    current_status = InfrastructureReport.canonical_status(report.get('status', 'Received'))
    if current_status == InfrastructureReport.STATUS_RESOLVED and current_user.get('role') != 'admin':
        return jsonify({'error': 'This defect report is already resolved and in read-only mode.'}), 400

    data = request.get_json() or {}
    outcome = str(data.get('closure_outcome') or data.get('outcome') or '').strip().lower()
    reason = str(data.get('reason') or data.get('notes') or '').strip()

    if outcome not in VALID_CLOSURE_OUTCOMES:
        return jsonify({
            'error': f"Invalid closure_outcome. Permitted values: {', '.join(VALID_CLOSURE_OUTCOMES.keys())}"
        }), 400

    if len(reason) < 5:
        return jsonify({
            'error': 'A brief professional reason (at least 5 characters) is required when closing a report.'
        }), 400

    now_iso = datetime.now(timezone.utc).isoformat()
    reviewer_id = str(current_user.get('_id') or current_user.get('user_id'))
    reviewer_name = current_user.get('name', 'Verified Civil Engineer')
    outcome_label = VALID_CLOSURE_OUTCOMES[outcome]

    meta = report.get('metadata') or {}
    submitter_id = str(report.get('user_id') or meta.get('submitted_by_id') or '')

    meta['professional_closure'] = {
        'outcome': outcome,
        'label': outcome_label,
        'reason': reason,
        'closed_by': reviewer_name,
        'closed_by_id': reviewer_id,
        'closed_at': now_iso,
    }
    meta['resolved_at'] = now_iso
    meta['requires_engineer_review'] = False
    meta['engineer_decision'] = 'Closed'
    meta['engineer_notes'] = reason
    meta['reviewer_id'] = reviewer_id
    meta['reviewed_by'] = reviewer_name
    meta['reviewed_at'] = now_iso

    history = meta.get('status_history', [])
    history.append({
        'status': InfrastructureReport.STATUS_RESOLVED,
        'timestamp': now_iso,
        'updated_by': f"{reviewer_name} (Reviewer)",
        'reviewer_id': reviewer_id,
        'closure_outcome': outcome,
        'note': f"Professional closure ({outcome_label}): {reason}",
    })
    meta['status_history'] = history

    db_service.update_many('safety_advisories', {'report_id': report_id}, {
        'status': 'inactive',
        'closed_at': now_iso,
        'closed_reason': f'Professional closure: {outcome_label}',
    })

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'status': InfrastructureReport.STATUS_RESOLVED,
        'metadata': meta,
        'last_updated_at': now_iso,
    })

    if submitter_id:
        from ..services.notification_service import notification_service
        notification_service.notify_citizen_report_status(
            submitter_id=submitter_id,
            report_id=report_id,
            previous_status=current_status,
            new_status=InfrastructureReport.STATUS_RESOLVED,
            decision=outcome_label,
            override_details=None,
            original_class=meta.get('defect_class', 'Defect'),
            original_severity=meta.get('relative_severity', 'Low'),
            notes=reason,
        )

    return jsonify({
        'message': f"Report closed professionally ({outcome_label}).",
        'report_id': report_id,
        'status': InfrastructureReport.STATUS_RESOLVED,
        'professional_closure': meta['professional_closure'],
        'resolved_at': now_iso,
    }), 200


@reviews_bp.route('/<assessment_id>', methods=['GET'])
@role_required('engineer', 'admin')
def get_review(current_user, assessment_id):
    """Retrieves professional review record for a defect assessment."""
    review = db_service.find_one('professional_reviews', {'assessment_id': assessment_id})
    if not review:
        return jsonify({'message': 'No review completed for this assessment yet.', 'review': None}), 200
    return jsonify({'review': review}), 200

@reviews_bp.route('/<report_id>/safety-advisory', methods=['POST'])
@role_required('engineer', 'admin')
def issue_safety_advisory(current_user, report_id):
    """
    FR-06 / Section S: Engineer-issued Report-Linked Safety Advisory.
    Controlled categories:
    - Exercise caution
    - Avoid this area
    - Dangerous road defect
    - Reduce speed / drive with caution
    - Inspection underway
    - Temporary access concern
    """
    import uuid
    from ..services.notification_service import notification_service

    ALLOWED_CATEGORIES = [
        'Exercise caution',
        'Avoid this area',
        'Dangerous road defect',
        'Reduce speed / drive with caution',
        'Inspection underway',
        'Temporary access concern'
    ]

    data = request.get_json() or {}
    category = data.get('category', '').strip()
    note = data.get('note', '').strip()

    if category not in ALLOWED_CATEGORIES:
        return jsonify({
            'error': f"Invalid advisory category. Permitted: {', '.join(ALLOWED_CATEGORIES)}"
        }), 400

    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Infrastructure report not found.'}), 404

    now_iso = datetime.now(timezone.utc).isoformat()
    eng_id = str(current_user.get('_id') or current_user.get('user_id'))
    eng_name = current_user.get('name', 'Civil Engineer')

    meta = report.get('metadata') or {}
    rep_loc = meta.get('location_name') or report.get('location_name') or report.get('location') or 'Monitored Infrastructure'
    rep_lat = report.get('latitude') or meta.get('latitude')
    rep_lng = report.get('longitude') or meta.get('longitude')

    advisory_doc = {
        'advisory_id': f"adv_{uuid.uuid4().hex[:10]}",
        'report_id': report_id,
        'category': category,
        'professional_note': note,
        'location_name': rep_loc,
        'latitude': rep_lat,
        'longitude': rep_lng,
        'issued_by_id': eng_id,
        'issued_by_name': eng_name,
        'issued_at': now_iso,
        'status': 'active'
    }

    # Store in report metadata
    meta['safety_advisory'] = advisory_doc
    db_service.update_one('infrastructure_reports', {'_id': report_id}, {'metadata': meta})

    # Record and dispatch operational notification
    notification_service.create_safety_advisory(advisory_doc)

    return jsonify({
        'message': 'Safety advisory published successfully.',
        'advisory': advisory_doc
    }), 201


@reviews_bp.route('/engineers/available', methods=['GET'])
@role_required('engineer', 'admin')
def get_available_engineers(current_user):
    """
    Returns list of accredited engineers eligible to be added as inspection collaborators.
    If report_id is provided, marks current lead engineer and existing collaborators.
    """
    report_id = request.args.get('report_id')
    lead_id = None
    collaborator_ids = set()
    if report_id:
        rep = db_service.find_one('infrastructure_reports', {'_id': report_id})
        if rep:
            meta = rep.get('metadata') or {}
            lead = meta.get('current_lead_engineer') or {}
            lead_id = str(lead.get('user_id') or meta.get('assigned_engineer_id') or '')
            for c in meta.get('collaborators', []):
                collaborator_ids.add(str(c.get('user_id')))

    all_users = db_service.find('users')
    engineers = []
    for u in all_users:
        if u.get('role') == 'engineer' and u.get('verification_status') == 'verified':
            u_id = str(u.get('_id') or u.get('user_id'))
            engineers.append({
                'user_id': u_id,
                'name': u.get('name', 'Certified Engineer'),
                'email': u.get('email', ''),
                'role': u.get('role', 'engineer'),
                'engineering_category': u.get('engineering_category', ''),
                'ebk_reg_no': u.get('ebk_reg_no') or u.get('professional_reg_no') or 'EBK-VERIFIED',
                'organization': u.get('organization', 'Public Infrastructure'),
                'is_current_lead': bool(lead_id and u_id == lead_id),
                'is_collaborator': bool(u_id in collaborator_ids)
            })

    return jsonify({
        'engineers': engineers,
        'available_engineers': engineers
    }), 200


READ_ONLY_COLLAB_ROLES = {'observer', 'advisory reviewer', 'read-only', 'viewer'}


def _check_case_edit_permission(current_user: dict, report: dict) -> tuple:
    """
    Server-side inspection case edit guard:
    - Administrators always have oversight access.
    - If no Lead Engineer is assigned yet, any verified Engineer may edit/initialize casework.
    - Once a Lead Engineer is assigned, only the Lead Engineer or an ACCEPTED collaborator
      with a non-read-only role may edit the Inspection Notebook or record field measurements.
    """
    if current_user.get('role') == 'admin':
        return True, ''

    current_user_id = str(current_user.get('_id') or current_user.get('user_id') or '')
    meta = report.get('metadata') or {}
    lead = meta.get('current_lead_engineer') or {}
    lead_id = str(lead.get('user_id') or meta.get('assigned_engineer_id') or '')

    if not lead_id or lead_id == current_user_id:
        return True, ''

    collaborators = meta.get('collaborators') or []
    for c in collaborators:
        if str(c.get('user_id')) == current_user_id:
            status = str(c.get('invitation_status') or 'pending').strip().lower()
            if status != 'accepted':
                return False, 'Forbidden: You must accept your collaboration invitation before editing this inspection case.'
            c_role = str(c.get('role') or '').strip().lower()
            if c_role in READ_ONLY_COLLAB_ROLES:
                return False, f"Forbidden: Your assigned role ({c.get('role')}) has read-only access to this inspection case."
            return True, ''

    return False, 'Forbidden: Only the assigned Lead Engineer or an accepted collaborating engineer may modify this inspection case.'


@reviews_bp.route('/report/<report_id>/collaborators', methods=['POST'])
@role_required('engineer', 'admin')
def add_collaborator(current_user, report_id):
    """
    Invites/assigns an accredited civil engineer as a collaborator on this defect inspection case.
    Authorized for Lead Engineer or Admin.
    """
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Report not found.'}), 404

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    meta = report.get('metadata') or {}
    lead = meta.get('current_lead_engineer') or {}
    lead_id = str(lead.get('user_id') or meta.get('assigned_engineer_id') or '')

    if current_user.get('role') != 'admin' and lead_id and lead_id != current_user_id:
        return jsonify({'error': 'Only the assigned Lead Engineer or an administrator may invite collaborators.'}), 403

    data = request.get_json() or {}
    engineer_id = str(data.get('engineer_id', '')).strip()
    role = data.get('role', 'Collaborator').strip() or 'Collaborator'
    invite_note = data.get('invite_note', '').strip()

    if not engineer_id:
        return jsonify({'error': 'engineer_id is required.'}), 400

    target_user = None
    for u in db_service.find('users'):
        if str(u.get('_id') or u.get('user_id')) == engineer_id:
            target_user = u
            break

    if not target_user:
        return jsonify({'error': 'Target engineer not found.'}), 404

    if target_user.get('role') != 'engineer' or target_user.get('verification_status') != 'verified':
        return jsonify({'error': 'Only verified civil engineers can be invited as collaborators.'}), 400

    if lead_id and engineer_id == lead_id:
        return jsonify({'error': 'Engineer is already the assigned Lead Engineer on this case.'}), 400

    collaborators = meta.get('collaborators', [])
    existing_idx = None
    for idx, c in enumerate(collaborators):
        if str(c.get('user_id')) == engineer_id:
            inv_st = str(c.get('invitation_status') or 'pending').strip().lower()
            if inv_st in ('pending', 'accepted'):
                return jsonify({'error': 'Engineer is already a collaborator on this case.'}), 400
            existing_idx = idx
            break

    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    expires_iso = (now_utc + timedelta(days=7)).isoformat()
    invitation_token = secrets.token_urlsafe(32)
    new_collab = {
        'user_id': engineer_id,
        'name': target_user.get('name', 'Certified Engineer'),
        'email': target_user.get('email', ''),
        'role': role,
        'invitation_status': 'pending',
        'invitation_token': invitation_token,
        'invited_by': current_user.get('name', 'Lead Engineer'),
        'invited_by_id': current_user_id,
        'invited_at': now_iso,
        'expires_at': expires_iso,
        'added_at': now_iso,
        'invite_note': invite_note
    }
    if existing_idx is not None:
        collaborators[existing_idx] = new_collab
    else:
        collaborators.append(new_collab)
    meta['collaborators'] = collaborators

    history = meta.get('status_history', [])
    history.append({
        'status': report.get('status'),
        'timestamp': now_iso,
        'updated_by': current_user.get('name', 'Lead Engineer'),
        'user_id': current_user_id,
        'note': f"Invited {target_user.get('name')} as {role}."
    })
    meta['status_history'] = history

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    import os
    from ..services.notification_service import notification_service
    from ..services.email_service import email_service
    loc = meta.get('location_name') or report.get('location_name') or 'Monitored defect'
    display_id = meta.get('display_id') or report.get('display_id') or report_id
    base_url = (os.getenv('APP_BASE_URL') or request.url_root or '').rstrip('/')
    invite_url = f"{base_url}/?invite_token={invitation_token}" if base_url else f"/?invite_token={invitation_token}"

    notification_service.create_notification(
        engineer_id,
        report_id,
        'assignment',
        'Inspection Collaboration Invite',
        f"You have been invited by {current_user.get('name')} as {role} for defect inspection at {loc}."
    )
    email_res = email_service.send_collaboration_invite_email(
        to_email=target_user.get('email', ''),
        invitee_name=target_user.get('name', 'Certified Engineer'),
        inviter_name=current_user.get('name', 'Lead Engineer'),
        role=role,
        report_id=report_id,
        location_name=loc,
        invite_url=invite_url,
        display_id=display_id,
    )

    return jsonify({
        'message': f"Engineer {target_user.get('name')} invited successfully.",
        'collaborator': new_collab,
        'collaborators': collaborators,
        'invitation_token': invitation_token,
        'invite_url': invite_url,
        'email_dispatched': bool(email_res.get('delivered', False))
    }), 201


def _find_invitation_by_token(token: str):
    """Locates the report and collaborator entry matching a secure invitation token."""
    clean_tok = (token or '').strip()
    if not clean_tok:
        return None, None
    for rep in db_service.find('infrastructure_reports'):
        meta = rep.get('metadata') or {}
        for c in (meta.get('collaborators') or []):
            if c.get('invitation_token') == clean_tok:
                return rep, c
    return None, None


@reviews_bp.route('/invitations/<token>', methods=['GET'])
@role_required('engineer', 'admin')
def get_invitation_details(current_user, token):
    """
    Retrieves safe invitation context for an authenticated verified Engineer opening an invitation link.
    Enforces recipient identity matching and 7-day expiration without exposing Citizen PII.
    """
    report, collab = _find_invitation_by_token(token)
    if not report or not collab:
        return jsonify({'error': 'Collaboration invitation not found or has been revoked.'}), 404

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    if str(collab.get('user_id')) != current_user_id and current_user.get('role') != 'admin':
        return jsonify({'error': 'Forbidden: This invitation was issued to a different Engineer account.'}), 403

    meta = report.get('metadata') or {}
    inv_status = str(collab.get('invitation_status') or 'pending').strip().lower()
    exp_str = collab.get('expires_at')
    if inv_status == 'pending' and exp_str:
        try:
            exp_dt = datetime.fromisoformat(exp_str)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                collab['invitation_status'] = 'expired'
                db_service.update_one('infrastructure_reports', {'_id': report['_id']}, {'metadata': meta})
                return jsonify({
                    'error': 'This collaboration invitation has expired. Please ask the Lead Engineer to send a new invitation.',
                    'invitation_status': 'expired'
                }), 410
        except Exception:
            pass

    lead = meta.get('current_lead_engineer') or {}
    lead_name = lead.get('name') or meta.get('assigned_engineer_name') or collab.get('invited_by', 'Lead Engineer')
    display_id = meta.get('display_id') or report.get('display_id') or f"REP-{str(report['_id'])[-6:].upper()}"

    return jsonify({
        'invitation': {
            'token': token,
            'report_id': str(report['_id']),
            'display_id': display_id,
            'location_name': meta.get('location_name') or 'Monitored Infrastructure',
            'asset_type': meta.get('asset_type') or 'Road / Pavement',
            'defect_class': meta.get('defect_class') or 'Infrastructure Defect',
            'lead_engineer_name': lead_name,
            'invited_by': collab.get('invited_by') or lead_name,
            'role': collab.get('role') or 'Collaborator',
            'invitation_status': inv_status,
            'invited_at': collab.get('invited_at'),
            'expires_at': exp_str,
            'invite_note': collab.get('invite_note') or ''
        }
    }), 200


@reviews_bp.route('/invitations/<token>/respond', methods=['POST'])
@role_required('engineer', 'admin')
def respond_invitation_by_token(current_user, token):
    """
    Accepts or declines a collaboration invitation via its secure token.
    Enforces recipient match, expiration, single-decision integrity, and preserves Lead Engineer ownership.
    """
    report, collab = _find_invitation_by_token(token)
    if not report or not collab:
        return jsonify({'error': 'Collaboration invitation not found or has been revoked.'}), 404

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    if str(collab.get('user_id')) != current_user_id and current_user.get('role') != 'admin':
        return jsonify({'error': 'Forbidden: You may only respond to your own collaboration invitations.'}), 403

    data = request.get_json() or {}
    raw_resp = str(
        data.get('response') or data.get('invitation_status') or data.get('action') or ''
    ).strip().lower()
    if raw_resp in ('accept', 'accepted'):
        normalized_status = 'accepted'
    elif raw_resp in ('reject', 'rejected', 'decline', 'declined'):
        normalized_status = 'rejected'
    else:
        return jsonify({'error': "Response must be 'accepted' or 'declined'."}), 400

    meta = report.get('metadata') or {}
    current_inv_status = str(collab.get('invitation_status') or 'pending').strip().lower()
    if current_inv_status == 'accepted':
        return jsonify({'error': 'This collaboration invitation has already been accepted.'}), 409
    if current_inv_status in ('rejected', 'declined'):
        return jsonify({'error': 'This collaboration invitation has already been declined.'}), 409
    if current_inv_status == 'expired':
        return jsonify({'error': 'This collaboration invitation has expired.'}), 410

    exp_str = collab.get('expires_at')
    if exp_str:
        try:
            exp_dt = datetime.fromisoformat(exp_str)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                collab['invitation_status'] = 'expired'
                db_service.update_one('infrastructure_reports', {'_id': report['_id']}, {'metadata': meta})
                return jsonify({'error': 'This collaboration invitation has expired. Please ask the Lead Engineer to send a new invitation.'}), 410
        except Exception:
            pass

    now_iso = datetime.now(timezone.utc).isoformat()
    collab['invitation_status'] = normalized_status
    collab['responded_at'] = now_iso

    history = meta.get('status_history', [])
    history.append({
        'status': report.get('status'),
        'timestamp': now_iso,
        'updated_by': current_user.get('name', 'Verified Engineer'),
        'user_id': current_user_id,
        'note': f"Collaboration invitation {normalized_status} by {collab.get('name', current_user.get('name'))} (role: {collab.get('role', 'Collaborator')})."
    })
    meta['status_history'] = history

    report_id = str(report['_id'])
    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    inviter_id = collab.get('invited_by_id')
    if inviter_id and str(inviter_id) != current_user_id:
        from ..services.notification_service import notification_service
        loc = meta.get('location_name') or 'Monitored defect'
        notification_service.create_notification(
            str(inviter_id),
            report_id,
            'assignment',
            f"Collaboration {normalized_status.title()}",
            f"{collab.get('name', 'Engineer')} has {normalized_status} the collaboration invite for {loc}."
        )

    display_id = meta.get('display_id') or report.get('display_id') or f"REP-{report_id[-6:].upper()}"
    msg = (
        "Invitation accepted. You can now view this defect report and participate in the assigned inspection."
        if normalized_status == 'accepted'
        else "Invitation declined. The Lead Engineer has been notified."
    )
    return jsonify({
        'message': msg,
        'invitation_status': normalized_status,
        'report_id': report_id,
        'display_id': display_id,
        'collaborator': collab
    }), 200


@reviews_bp.route('/report/<report_id>/collaborators/respond', methods=['POST'])
@role_required('engineer', 'admin')
def respond_collaborator_invitation(current_user, report_id):
    """
    Allows an invited verified engineer to accept or reject a case collaboration invitation.
    """
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Report not found.'}), 404

    data = request.get_json() or {}
    raw_resp = str(
        data.get('response') or data.get('invitation_status') or data.get('status') or data.get('action') or ''
    ).strip().lower()
    if raw_resp in ('accept', 'accepted'):
        normalized_status = 'accepted'
    elif raw_resp in ('reject', 'rejected', 'decline', 'declined'):
        normalized_status = 'rejected'
    else:
        return jsonify({'error': "Response must be 'accepted' or 'rejected'."}), 400

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    target_id = str(data.get('engineer_id') or current_user_id).strip()
    if target_id != current_user_id and current_user.get('role') != 'admin':
        return jsonify({'error': 'Forbidden: You may only respond to your own collaboration invitations.'}), 403

    meta = report.get('metadata') or {}
    collaborators = meta.get('collaborators', [])
    matched = None
    for c in collaborators:
        if str(c.get('user_id')) == target_id:
            matched = c
            break

    if not matched:
        return jsonify({'error': 'Collaboration invitation not found for this engineer.'}), 404

    # Enforce invitation expiration on accept
    exp_str = matched.get('expires_at')
    if normalized_status == 'accepted' and exp_str:
        try:
            exp_dt = datetime.fromisoformat(exp_str)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                matched['invitation_status'] = 'expired'
                db_service.update_one('infrastructure_reports', {'_id': report_id}, {'metadata': meta})
                return jsonify({'error': 'This collaboration invitation has expired. Please ask the Lead Engineer to send a new invitation.'}), 410
        except Exception:
            pass

    now_iso = datetime.now(timezone.utc).isoformat()
    matched['invitation_status'] = normalized_status
    matched['responded_at'] = now_iso
    meta['collaborators'] = collaborators

    history = meta.get('status_history', [])
    history.append({
        'status': report.get('status'),
        'timestamp': now_iso,
        'updated_by': current_user.get('name', 'Verified Engineer'),
        'user_id': current_user_id,
        'note': f"Collaboration invitation {normalized_status} by {matched.get('name', current_user.get('name'))}."
    })
    meta['status_history'] = history

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    inviter_id = matched.get('invited_by_id')
    if inviter_id and str(inviter_id) != current_user_id:
        from ..services.notification_service import notification_service
        loc = meta.get('location_name') or report.get('location_name') or 'Monitored defect'
        notification_service.create_notification(
            str(inviter_id),
            report_id,
            'assignment',
            f"Collaboration {normalized_status.title()}",
            f"{matched.get('name', 'Engineer')} has {normalized_status} the collaboration invite for {loc}."
        )

    return jsonify({
        'message': f"Collaboration invitation {normalized_status}.",
        'collaborator': matched,
        'collaborators': collaborators
    }), 200


@reviews_bp.route('/report/<report_id>/collaborators/<engineer_id>', methods=['DELETE'])
@role_required('engineer', 'admin')
def remove_collaborator(current_user, report_id, engineer_id):
    """
    Removes a collaborator from the inspection case.
    Authorized for Lead Engineer or Admin.
    """
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Report not found.'}), 404

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    meta = report.get('metadata') or {}
    lead = meta.get('current_lead_engineer') or {}
    lead_id = str(lead.get('user_id') or meta.get('assigned_engineer_id') or '')

    if current_user.get('role') != 'admin' and lead_id and lead_id != current_user_id:
        return jsonify({'error': 'Only the assigned Lead Engineer or an administrator may remove collaborators.'}), 403

    collaborators = meta.get('collaborators', [])
    updated = [c for c in collaborators if str(c.get('user_id')) != str(engineer_id)]
    if len(updated) == len(collaborators):
        return jsonify({'error': 'Collaborator not found on this case.'}), 404

    now_iso = datetime.now(timezone.utc).isoformat()
    meta['collaborators'] = updated
    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    return jsonify({
        'message': 'Collaborator removed successfully.',
        'collaborators': updated
    }), 200


@reviews_bp.route('/report/<report_id>/transfer-lead', methods=['POST'])
@role_required('engineer', 'admin')
def transfer_lead_engineer(current_user, report_id):
    """
    Transfers Lead Engineer responsibility with mandatory transfer reason.
    Authorized for current Lead Engineer or Admin.
    """
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Report not found.'}), 404

    current_user_id = str(current_user.get('_id') or current_user.get('user_id'))
    meta = report.get('metadata') or {}
    lead = meta.get('current_lead_engineer') or {}
    lead_id = str(lead.get('user_id') or meta.get('assigned_engineer_id') or '')

    if current_user.get('role') != 'admin' and lead_id and lead_id != current_user_id:
        return jsonify({'error': 'Only the current Lead Engineer or an administrator may transfer case leadership.'}), 403

    data = request.get_json() or {}
    new_lead_id = str(data.get('new_lead_engineer_id') or data.get('new_lead_id') or '').strip()
    reason = str(data.get('transfer_reason') or data.get('reason') or '').strip()

    if not new_lead_id:
        return jsonify({'error': 'new_lead_engineer_id is required.'}), 400
    if not reason:
        return jsonify({'error': 'A formal transfer reason is required.'}), 400

    target_user = None
    for u in db_service.find('users'):
        if str(u.get('_id') or u.get('user_id')) == new_lead_id:
            target_user = u
            break

    if not target_user:
        return jsonify({'error': 'Target engineer not found.'}), 404

    if target_user.get('role') != 'engineer' or target_user.get('verification_status') != 'verified':
        return jsonify({'error': 'Lead responsibility can only be transferred to a verified civil engineer.'}), 400

    now_iso = datetime.now(timezone.utc).isoformat()
    old_lead_name = lead.get('name') or meta.get('assigned_engineer_name', current_user.get('name', 'Certified Engineer'))
    old_lead_email = lead.get('email') or meta.get('assigned_engineer_email', '')

    transfer_history = meta.get('lead_transfer_history', [])
    transfer_history.append({
        'from_user_id': lead_id or current_user_id,
        'from_name': old_lead_name,
        'to_user_id': new_lead_id,
        'to_name': target_user.get('name', 'Certified Engineer'),
        'reason': reason,
        'timestamp': now_iso,
        'authorized_by': current_user.get('name')
    })
    meta['lead_transfer_history'] = transfer_history

    new_lead_doc = {
        'user_id': new_lead_id,
        'name': target_user.get('name', 'Certified Engineer'),
        'email': target_user.get('email', ''),
        'assigned_at': now_iso
    }
    meta['current_lead_engineer'] = new_lead_doc
    meta['assigned_engineer_id'] = new_lead_id
    meta['assigned_engineer_name'] = target_user.get('name', 'Certified Engineer')
    meta['assigned_engineer_email'] = target_user.get('email', '')

    # Retain previous lead in collaborators team, remove promoted lead from collaborators
    collaborators = meta.get('collaborators', [])
    updated_collabs = [c for c in collaborators if str(c.get('user_id')) != new_lead_id]
    if lead_id and lead_id != new_lead_id and not any(str(c.get('user_id')) == lead_id for c in updated_collabs):
        updated_collabs.append({
            'user_id': lead_id,
            'name': old_lead_name,
            'email': old_lead_email,
            'role': 'Former Lead Engineer',
            'invitation_status': 'accepted',
            'invited_at': now_iso,
            'invited_by': current_user.get('name', 'Certified Engineer')
        })
    meta['collaborators'] = updated_collabs

    history = meta.get('status_history', [])
    history.append({
        'status': report.get('status'),
        'timestamp': now_iso,
        'updated_by': current_user.get('name', 'Lead Engineer'),
        'user_id': current_user_id,
        'note': f"Lead responsibility transferred from {old_lead_name} to {target_user.get('name')}. Reason: {reason}"
    })
    meta['status_history'] = history

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    from ..services.notification_service import notification_service
    loc = meta.get('location_name') or report.get('location_name') or 'Monitored defect'
    notification_service.create_notification(
        new_lead_id,
        report_id,
        'lead_assignment',
        'Lead Engineer Assigned',
        f"You are now the Lead Engineer for defect casework at {loc}. Transferred by {current_user.get('name')}: {reason}"
    )

    return jsonify({
        'message': f"Lead responsibility transferred to {target_user.get('name')}.",
        'current_lead_engineer': new_lead_doc,
        'lead_engineer': new_lead_doc
    }), 200


def process_field_measurements(data: dict, current_user: dict, default_defect: str = 'Pothole') -> tuple:
    """
    Processes, normalizes, and validates physical engineering measurements.
    Computes FHWA LTPP depth classification for potholes if valid measured depth exists.
    Maintains strict separation: does NOT infer depth or crack width from monocular images.
    """
    defect_type = (data.get('defect_type') or data.get('defect_class') or default_defect or 'Pothole').strip()
    reviewer_id = str(current_user.get('_id') or current_user.get('user_id'))
    reviewer_name = current_user.get('name', 'Certified Engineer')
    ebk_reg = current_user.get('registration_number') or current_user.get('ebk_number') or ''
    now_iso = datetime.now(timezone.utc).isoformat()
    measured_at = data.get('measured_at') or data.get('timestamp') or now_iso
    method = (data.get('method') or data.get('instrument') or 'Direct Field Measurement').strip()
    notes = (data.get('notes') or '').strip()

    measurements = {}
    fhwa_assessment = None

    if 'pothole' in defect_type.lower():
        depth = data.get('max_depth') if data.get('max_depth') is not None else data.get('depth')
        unit = (data.get('depth_unit') or data.get('unit') or 'mm').strip().lower()
        length = data.get('length')
        width = data.get('width')

        depth_mm = severity_service.normalize_measurement(depth, unit) if depth is not None else None
        length_mm = severity_service.normalize_measurement(length, unit) if length is not None else None
        width_mm = severity_service.normalize_measurement(width, unit) if width is not None else None

        measurements = {
            'max_depth_raw': depth,
            'max_depth_mm': depth_mm,
            'length_raw': length,
            'length_mm': length_mm,
            'width_raw': width,
            'width_mm': width_mm,
            'unit': unit,
            'method': method,
            'notes': notes
        }

        if depth_mm is not None:
            fhwa_assessment = severity_service.assess_pothole_fhwa(depth_mm, 'mm')
            if fhwa_assessment:
                fhwa_assessment['assessed_by'] = reviewer_name
                fhwa_assessment['assessed_by_id'] = reviewer_id
                fhwa_assessment['assessed_at'] = now_iso

    elif 'crack' in defect_type.lower():
        width = data.get('crack_width') if data.get('crack_width') is not None else data.get('width')
        length = data.get('crack_length') if data.get('crack_length') is not None else data.get('length')
        unit = (data.get('unit') or 'mm').strip().lower()
        crack_type = (data.get('crack_type') or data.get('crack_pattern') or '').strip()

        width_mm = severity_service.normalize_measurement(width, unit) if width is not None else None
        length_mm = severity_service.normalize_measurement(length, unit) if length is not None else None

        measurements = {
            'crack_type': crack_type,
            'crack_width_raw': width,
            'crack_width_mm': width_mm,
            'crack_length_raw': length,
            'crack_length_mm': length_mm,
            'unit': unit,
            'method': method,
            'notes': notes
        }
        # Apply FHWA LTPP crack-width rule ONLY when crack_type is Longitudinal/Transverse/Block and width is valid
        if width_mm is not None:
            fhwa_assessment = severity_service.assess_crack_fhwa(width_mm, 'mm', crack_type)
            if fhwa_assessment:
                fhwa_assessment['assessed_by'] = reviewer_name
                fhwa_assessment['assessed_by_id'] = reviewer_id
                fhwa_assessment['assessed_at'] = now_iso

    else:
        # Surface deterioration or general civil asset distress
        area = data.get('area') if data.get('area') is not None else data.get('area_m2')
        length = data.get('length')
        width = data.get('width')
        unit = (data.get('unit') or 'm').strip().lower()
        distress_subtype = (data.get('distress_subtype') or 'Raveling / Weathering').strip()

        def _safe_nonneg_float(val):
            if val is None or val == '':
                return None
            try:
                f = float(val)
                return round(f, 3) if f >= 0.0 else None
            except (ValueError, TypeError):
                return None

        measurements = {
            'distress_subtype': distress_subtype,
            'area_m2': _safe_nonneg_float(area),
            'length': _safe_nonneg_float(length),
            'width': _safe_nonneg_float(width),
            'unit': unit,
            'method': method,
            'notes': notes
        }
        # No single FHWA numeric severity formula applies to generic Surface deterioration
        fhwa_assessment = None

    record = {
        'source': 'professional_field_measurement',
        'defect_type': defect_type,
        'method': method,
        'measurements': measurements,
        'engineering_assessment': fhwa_assessment,
        'engineer_id': reviewer_id,
        'engineer_name': reviewer_name,
        'assessed_by_id': reviewer_id,
        'assessed_by': reviewer_name,
        'registration_number': ebk_reg,
        'timestamp': measured_at,
        'notes': notes
    }

    return record, fhwa_assessment


@reviews_bp.route('/report/<report_id>/inspection-notebook', methods=['POST', 'PUT'])
@role_required('engineer', 'admin')
def update_inspection_notebook(current_user, report_id):
    """
    Sections 30-33 & 43: Saves inspection checklist, visual note cards, evidence, and compliance context.
    Includes concurrency detection (expected_updated_at), physical measurements, and user attribution.
    """
    if current_user.get('role') not in ['engineer', 'admin']:
        return jsonify({'error': 'Forbidden: Only verified civil engineers or administrators may modify the inspection notebook.'}), 403

    data = request.get_json() or {}
    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Infrastructure report not found.'}), 404

    can_edit, edit_err = _check_case_edit_permission(current_user, report)
    if not can_edit:
        return jsonify({'error': edit_err}), 403

    now_iso = datetime.now(timezone.utc).isoformat()
    meta = report.get('metadata') or {}
    notebook = meta.get('inspection_notebook') or {}

    expected_updated_at = data.get('expected_updated_at')
    if expected_updated_at and notebook.get('last_updated_at'):
        if expected_updated_at != notebook.get('last_updated_at'):
            return jsonify({
                'error': 'Inspection notebook was modified by another engineer since you loaded it. Please reload the latest changes.',
                'current_notebook': notebook,
                'conflict': True
            }), 409

    author_name = current_user.get('name', 'Civil Engineer')
    author_id = str(current_user.get('_id') or current_user.get('user_id'))

    cl = data.get('checklist') or data.get('inspection_checklist')
    if cl is not None:
        prev_by_key = {}
        for prev in (notebook.get('checklist') or []):
            if isinstance(prev, dict):
                pkey = str(prev.get('id') or prev.get('text') or '')
                if pkey:
                    prev_by_key[pkey] = prev

        enriched_cl = []
        for item in cl:
            if isinstance(item, dict):
                copy_item = dict(item)
                pkey = str(copy_item.get('id') or copy_item.get('text') or '')
                prev_item = prev_by_key.get(pkey, {})
                prev_history = list(prev_item.get('na_history') or copy_item.get('na_history') or [])
                was_na = bool(prev_item.get('is_na') or prev_item.get('status') in ('not_applicable', 'na'))
                prev_reason = str(prev_item.get('na_reason') or '').strip()

                is_na = bool(copy_item.get('is_na') or copy_item.get('status') in ('not_applicable', 'na'))
                if is_na:
                    na_reason = str(copy_item.get('na_reason') or copy_item.get('reason') or '').strip()
                    if not na_reason:
                        return jsonify({
                            'error': f"A documented justification (na_reason) is required when marking objective '{copy_item.get('text', 'Item')}' as Not Applicable."
                        }), 400
                    copy_item['is_na'] = True
                    copy_item['status'] = 'not_applicable'
                    copy_item['na_reason'] = na_reason
                    if not copy_item.get('na_by') or not was_na:
                        copy_item['na_by'] = author_name
                        copy_item['na_by_id'] = author_id
                        copy_item['na_at'] = copy_item.get('na_at') or now_iso
                    if not was_na or prev_reason != na_reason:
                        prev_history.append({
                            'action': 'marked_na' if not was_na else 'updated_na_reason',
                            'previous_reason': prev_reason or None,
                            'reason': na_reason,
                            'by': author_name,
                            'by_id': author_id,
                            'at': now_iso
                        })
                elif was_na:
                    # Preserve prior N/A decision in audit history when re-enabled
                    prev_history.append({
                        'action': 're_enabled',
                        'previous_reason': prev_reason or None,
                        'reason': None,
                        'by': author_name,
                        'by_id': author_id,
                        'at': now_iso
                    })
                    copy_item['is_na'] = False
                if prev_history:
                    copy_item['na_history'] = prev_history

                is_done = bool(copy_item.get('completed') or copy_item.get('status') == 'completed')
                if is_done and not copy_item.get('completed_by'):
                    copy_item['completed_by'] = author_name
                    copy_item['completed_by_id'] = author_id
                    copy_item['completed_at'] = copy_item.get('completed_at') or now_iso
                enriched_cl.append(copy_item)
            else:
                enriched_cl.append(item)
        notebook['checklist'] = enriched_cl
    if 'note_cards' in data:
        enriched_cards = []
        for card in (data.get('note_cards') or []):
            if isinstance(card, dict):
                copy_card = dict(card)
                if not copy_card.get('author_name'):
                    copy_card['author_name'] = author_name
                    copy_card['author_id'] = author_id
                enriched_cards.append(copy_card)
            else:
                enriched_cards.append(card)
        notebook['note_cards'] = enriched_cards
    if 'evidence' in data:
        notebook['evidence'] = data['evidence']
    if 'compliance_context' in data:
        notebook['compliance_context'] = data['compliance_context']
    if 'summary_notes' in data:
        notebook['summary_notes'] = data['summary_notes']

    # Process field measurements if provided (preserve history; never silently overwrite)
    if 'physical_measurements' in data:
        p_raw = data['physical_measurements']
        def_class = meta.get('defect_class') or report.get('defect_class') or 'Pothole'
        p_rec, p_fhwa = process_field_measurements(p_raw, current_user, default_defect=def_class)
        meas_hist = list(meta.get('physical_measurement_history') or [])
        meas_hist.append(p_rec)
        meta['physical_measurement_history'] = meas_hist
        notebook['physical_measurement_history'] = meas_hist
        notebook['physical_measurements'] = p_rec
        meta['physical_measurements'] = p_rec
        notebook['physical_engineering_assessment'] = p_fhwa
        meta['physical_engineering_assessment'] = p_fhwa

    # Compute and persist 4-phase inspection progression (never auto-resolves final report)
    progress = calculate_inspection_progress(
        notebook.get('checklist') or [],
        report.get('asset_type') or meta.get('asset_type') or ''
    )
    notebook['progress'] = progress
    meta['inspection_progress'] = progress

    notebook['last_updated_at'] = now_iso
    notebook['last_updated_by'] = current_user.get('name', 'Civil Engineer')
    notebook['last_updated_by_id'] = str(current_user.get('_id') or current_user.get('user_id'))

    meta['inspection_notebook'] = notebook

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    return jsonify({
        'message': 'Inspection notebook updated successfully.',
        'inspection_notebook': notebook,
        'inspection_progress': progress
    }), 200


@reviews_bp.route('/report/<report_id>/measurements', methods=['POST'])
@role_required('engineer', 'admin')
def record_physical_measurements(current_user, report_id):
    """
    Records professional physical field measurements (e.g. pothole depth, crack width).
    Strictly role-protected: Citizens cannot submit engineering measurements (returns 403).
    Computes FHWA LTPP depth classification for potholes if valid measured depth exists.
    """
    if current_user.get('role') not in ['engineer', 'admin']:
        return jsonify({'error': 'Forbidden: Only verified civil engineers or administrators may record physical measurements.'}), 403

    report = db_service.find_one('infrastructure_reports', {'_id': report_id})
    if not report:
        return jsonify({'error': 'Infrastructure report not found.'}), 404

    can_edit, edit_err = _check_case_edit_permission(current_user, report)
    if not can_edit:
        return jsonify({'error': edit_err}), 403

    data = request.get_json() or {}
    meta = report.get('metadata') or {}
    def_class = meta.get('defect_class') or report.get('defect_class') or 'Pothole'

    p_rec, p_fhwa = process_field_measurements(data, current_user, default_defect=def_class)

    now_iso = datetime.now(timezone.utc).isoformat()
    meas_hist = list(meta.get('physical_measurement_history') or [])
    meas_hist.append(p_rec)
    meta['physical_measurement_history'] = meas_hist
    meta['physical_measurements'] = p_rec
    meta['physical_engineering_assessment'] = p_fhwa

    notebook = meta.get('inspection_notebook') or {}
    notebook['physical_measurement_history'] = meas_hist
    notebook['physical_measurements'] = p_rec
    notebook['physical_engineering_assessment'] = p_fhwa
    notebook['last_updated_at'] = now_iso
    notebook['last_updated_by'] = current_user.get('name', 'Civil Engineer')
    notebook['last_updated_by_id'] = str(current_user.get('_id') or current_user.get('user_id'))
    meta['inspection_notebook'] = notebook

    history = meta.get('status_history', [])
    meas_summary = f"{p_rec['defect_type']} physical measurement recorded"
    if p_fhwa:
        dim_lbl = f"{p_fhwa['measured_depth_mm']}mm" if 'measured_depth_mm' in p_fhwa else f"{p_fhwa.get('measured_width_mm')}mm"
        meas_summary += f" [FHWA LTPP: {p_fhwa['category']} severity ({dim_lbl})]"
    history.append({
        'status': report.get('status'),
        'timestamp': now_iso,
        'updated_by': current_user.get('name', 'Certified Engineer'),
        'user_id': str(current_user.get('_id') or current_user.get('user_id')),
        'note': meas_summary
    })
    meta['status_history'] = history

    db_service.update_one('infrastructure_reports', {'_id': report_id}, {
        'metadata': meta,
        'last_updated_at': now_iso
    })

    return jsonify({
        'message': 'Physical field measurement and engineering assessment recorded successfully.',
        'physical_measurements': p_rec,
        'engineering_assessment': p_fhwa
    }), 201


