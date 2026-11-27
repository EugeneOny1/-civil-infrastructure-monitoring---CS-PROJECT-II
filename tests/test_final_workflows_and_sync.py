"""
Comprehensive Regression Tests for Final InfraVision Workflows:
- Secure Engineer collaboration invitation tokens, recipient checks, expiration, repeated acceptance, Lead ownership
- Dashboard KPI split: My Lead Cases vs Cases Shared With Me (strictly accepted collaborations)
- Inspection notebook N/A audit history & 4-phase progression synchronized with Infrastructure Map
- Professional closure for no-detection/unsuitable reports + 7-day operational map retention policy
- FHWA physical measurement persistence + public-safe Infrastructure Map popup synchronization
- Frontend JS syntax & mobile Defect Review CSS guards
"""

import io
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
from PIL import Image
from werkzeug.security import generate_password_hash

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / 'backend'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.database import db_service
from app.services.inference import inference_service


class TestFinalWorkflowsAndSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app('testing')
        cls.client = cls.app.test_client()
        cls.fixtures_dir = REPO_ROOT / 'tests' / 'fixtures' / 'images'
        cls.created_report_ids = []
        cls.created_user_ids = []

        # Create two isolated verified collaborator engineers for multi-engineer tests
        now_iso = datetime.now(timezone.utc).isoformat()
        cls.collab_id = db_service.insert('users', {
            'name': 'Eng. Test Collaborator',
            'email': 'collab.engineer.test@kenha.go.ke',
            'password_hash': generate_password_hash('Collab@123!'),
            'role': 'engineer',
            'verification_status': 'verified',
            'two_factor_enabled': True,
            'professional_reg_no': 'A99101',
            'engineering_category': 'Professional Engineer',
            'created_at': now_iso,
        })
        cls.other_eng_id = db_service.insert('users', {
            'name': 'Eng. Unrelated Reviewer',
            'email': 'other.engineer.test@kenha.go.ke',
            'password_hash': generate_password_hash('Other@123!'),
            'role': 'engineer',
            'verification_status': 'verified',
            'two_factor_enabled': True,
            'professional_reg_no': 'A99102',
            'engineering_category': 'Professional Engineer',
            'created_at': now_iso,
        })
        cls.created_user_ids.extend([cls.collab_id, cls.other_eng_id])

        cls.citizen_token = cls._login('citizen@strathmore.edu', 'Citizen@123')
        cls.lead_token = cls._login('engineer@kenha.go.ke', 'Engineer@123')
        cls.collab_token = cls._login('collab.engineer.test@kenha.go.ke', 'Collab@123!')
        cls.other_token = cls._login('other.engineer.test@kenha.go.ke', 'Other@123!')

    @classmethod
    def _login(cls, email, password):
        res = cls.client.post('/api/auth/login', json={'email': email, 'password': password})
        data = res.get_json() or {}
        if data.get('require_2fa'):
            res2 = cls.client.post('/api/auth/verify-2fa', json={
                'user_id': data.get('user_id'),
                'otp': data.get('demo_otp'),
            })
            return (res2.get_json() or {}).get('token')
        return data.get('token')

    @classmethod
    def tearDownClass(cls):
        for rid in cls.created_report_ids:
            db_service.delete_one('infrastructure_reports', {'_id': rid})
            db_service.delete_many('submitted_images', {'report_id': rid})
            db_service.delete_many('ai_assessments', {'report_id': rid})
        for uid in cls.created_user_ids:
            db_service.delete_one('users', {'_id': uid})

    def _submit_pothole_report(self, location='Thika Road KM 8'):
        img_bytes = (self.fixtures_dir / 'seed_pothole.jpg').read_bytes()
        res = self.client.post(
            '/api/reports',
            headers={'Authorization': f'Bearer {self.citizen_token}'},
            data={
                'images': (io.BytesIO(img_bytes), 'seed_pothole.jpg'),
                'asset_type': 'Road / Pavement',
                'location': location,
                'latitude': '-1.2210',
                'longitude': '36.8901',
                'description': 'Workflow regression test report',
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(res.status_code, 201)
        rid = res.get_json()['report_id']
        self.created_report_ids.append(rid)
        return rid

    def test_01_v21_configuration_preserved(self):
        """Confirms original V2.1 global threshold 0.30 and NMS IoU 0.50 remain unchanged."""
        self.assertEqual(inference_service.confidence_threshold, 0.30)
        self.assertEqual(inference_service.iou_threshold, 0.50)
        self.assertEqual(inference_service.model_version, 'ssd_mobilenet_v2_lr00015_step1500_v2_1')

    def test_02_invitation_token_security_acceptance_and_kpi_split(self):
        """Tests secure token invite, wrong-recipient 403, expiry 410, acceptance, repeat 409, Lead retention & KPI split."""
        rid = self._submit_pothole_report('Langata Road KM 4')
        lead_hdr = {'Authorization': f'Bearer {self.lead_token}'}
        collab_hdr = {'Authorization': f'Bearer {self.collab_token}'}
        other_hdr = {'Authorization': f'Bearer {self.other_token}'}

        # Lead verifies report to establish Lead Engineer ownership
        r_ver = self.client.post(
            f'/api/reviews/report/{rid}',
            headers=lead_hdr,
            json={'decision': 'Confirmed', 'target_status': 'Verified', 'notes': 'Verified pothole.'},
        )
        self.assertEqual(r_ver.status_code, 200)

        # Lead invites collaborator -> receives secure token & URL
        r_inv = self.client.post(
            f'/api/reviews/report/{rid}/collaborators',
            headers=lead_hdr,
            json={'engineer_id': self.collab_id, 'role': 'Structural Reviewer', 'invite_note': 'Please review drainage.'},
        )
        self.assertEqual(r_inv.status_code, 201)
        inv_body = r_inv.get_json()
        token = inv_body.get('invitation_token')
        self.assertTrue(token and len(token) >= 20)
        self.assertIn(f'invite_token={token}', inv_body.get('invite_url', ''))

        # Pending invitation must NOT count in Cases Shared With Me
        sum_before = self.client.get('/api/analytics/summary', headers=collab_hdr).get_json()
        shared_before = sum_before.get('shared_cases_count', 0)

        # Wrong engineer cannot view or accept the invitation
        r_wrong_get = self.client.get(f'/api/reviews/invitations/{token}', headers=other_hdr)
        self.assertEqual(r_wrong_get.status_code, 403)
        r_wrong_post = self.client.post(
            f'/api/reviews/invitations/{token}/respond',
            headers=other_hdr,
            json={'response': 'accepted'},
        )
        self.assertEqual(r_wrong_post.status_code, 403)

        # Intended engineer fetches safe invitation details (no Citizen PII)
        r_get_inv = self.client.get(f'/api/reviews/invitations/{token}', headers=collab_hdr)
        self.assertEqual(r_get_inv.status_code, 200)
        inv_info = r_get_inv.get_json()['invitation']
        self.assertEqual(inv_info['report_id'], rid)
        self.assertEqual(inv_info['role'], 'Structural Reviewer')
        self.assertNotIn('citizen_email', inv_info)

        # Intended engineer explicitly accepts invitation
        r_acc = self.client.post(
            f'/api/reviews/invitations/{token}/respond',
            headers=collab_hdr,
            json={'response': 'accepted'},
        )
        self.assertEqual(r_acc.status_code, 200)
        self.assertIn('Invitation accepted', r_acc.get_json()['message'])

        # Repeated acceptance returns 409 Conflict
        r_dup = self.client.post(
            f'/api/reviews/invitations/{token}/respond',
            headers=collab_hdr,
            json={'response': 'accepted'},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Lead Engineer ownership is preserved unchanged
        rep_doc = db_service.find_one('infrastructure_reports', {'_id': rid})
        lead_doc = (rep_doc.get('metadata') or {}).get('current_lead_engineer') or {}
        self.assertNotEqual(str(lead_doc.get('user_id')), str(self.collab_id))

        # Accepted invitation IS now counted in Cases Shared With Me
        sum_after = self.client.get('/api/analytics/summary', headers=collab_hdr).get_json()
        self.assertEqual(sum_after.get('shared_cases_count'), shared_before + 1)

        # Expired token test (invite other_eng_id then backdate expires_at)
        r_inv2 = self.client.post(
            f'/api/reviews/report/{rid}/collaborators',
            headers=lead_hdr,
            json={'engineer_id': self.other_eng_id, 'role': 'Field Inspector'},
        )
        self.assertEqual(r_inv2.status_code, 201)
        tok2 = r_inv2.get_json()['invitation_token']
        rep_doc2 = db_service.find_one('infrastructure_reports', {'_id': rid})
        for c in rep_doc2['metadata']['collaborators']:
            if c.get('invitation_token') == tok2:
                c['expires_at'] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        db_service.update_one('infrastructure_reports', {'_id': rid}, {'metadata': rep_doc2['metadata']})
        r_exp = self.client.get(f'/api/reviews/invitations/{tok2}', headers=other_hdr)
        self.assertEqual(r_exp.status_code, 410)

    def test_03_notebook_na_audit_phase_progression_and_map_sync(self):
        """Tests N/A justification + audit history, 4-phase progression, and Infrastructure Map progress circle."""
        rid = self._submit_pothole_report('Waiyaki Way KM 6')
        lead_hdr = {'Authorization': f'Bearer {self.lead_token}'}

        # Move report to Verified -> Under Review
        self.client.post(f'/api/reviews/report/{rid}', headers=lead_hdr, json={'decision': 'Confirmed', 'target_status': 'Verified', 'notes': 'Verified.'})
        self.client.post(f'/api/reviews/report/{rid}', headers=lead_hdr, json={'decision': 'Confirmed', 'target_status': 'Under Review', 'notes': 'Starting inspection.'})

        rep = db_service.find_one('infrastructure_reports', {'_id': rid})
        checklist = list(rep['metadata']['inspection_notebook']['checklist'])

        # 1. N/A without reason must fail (400)
        bad_cl = [dict(c) for c in checklist]
        bad_cl[2]['is_na'] = True
        bad_cl[2]['status'] = 'not_applicable'
        bad_cl[2]['na_reason'] = ''
        r_bad = self.client.post(f'/api/reviews/report/{rid}/inspection-notebook', headers=lead_hdr, json={'checklist': bad_cl})
        self.assertEqual(r_bad.status_code, 400)

        # 2. Complete Phase 1 (checks 1-2 done, check 3 N/A with reason)
        phase1_cl = [dict(c) for c in checklist]
        phase1_cl[0]['completed'] = True
        phase1_cl[0]['status'] = 'completed'
        phase1_cl[1]['completed'] = True
        phase1_cl[1]['status'] = 'completed'
        phase1_cl[2]['is_na'] = True
        phase1_cl[2]['status'] = 'not_applicable'
        phase1_cl[2]['na_reason'] = 'Single isolated pothole; no adjacent cracking.'
        r_p1 = self.client.post(f'/api/reviews/report/{rid}/inspection-notebook', headers=lead_hdr, json={'checklist': phase1_cl})
        self.assertEqual(r_p1.status_code, 200)
        p1_body = r_p1.get_json()
        self.assertEqual(p1_body['inspection_progress']['phases_completed'], 1)
        self.assertEqual(p1_body['inspection_progress']['quarters'], 1)
        self.assertEqual(p1_body['inspection_progress']['current_phase'], 2)
        self.assertEqual(len(p1_body['inspection_notebook']['checklist'][2].get('na_history', [])), 1)

        # 3. Map API reflects quarters == 1 from persisted notebook state
        map_pts = self.client.get('/api/reports/map', headers=lead_hdr).get_json()['points']
        pt = next((p for p in map_pts if p['report_id'] == rid), None)
        self.assertIsNotNone(pt)
        self.assertEqual(pt['inspection_progress']['quarters'], 1)

        # 4. Re-enabling the N/A objective preserves prior N/A audit history
        reenable_cl = [dict(c) for c in p1_body['inspection_notebook']['checklist']]
        reenable_cl[2]['is_na'] = False
        reenable_cl[2]['status'] = 'pending'
        r_re = self.client.post(f'/api/reviews/report/{rid}/inspection-notebook', headers=lead_hdr, json={'checklist': reenable_cl})
        self.assertEqual(r_re.status_code, 200)
        hist = r_re.get_json()['inspection_notebook']['checklist'][2].get('na_history', [])
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[1]['action'], 're_enabled')

    def test_04_no_detection_professional_closure_and_seven_day_policy(self):
        """Tests professional closure for zero-detection report and verifies 7-day operational map retention."""
        blank = Image.fromarray(np.zeros((300, 300, 3), dtype=np.uint8))
        buf = io.BytesIO()
        blank.save(buf, format='JPEG')
        buf.seek(0)
        r_sub = self.client.post(
            '/api/reports',
            headers={'Authorization': f'Bearer {self.citizen_token}'},
            data={
                'images': (buf, 'blank_road.jpg'),
                'asset_type': 'Road / Pavement',
                'location': 'Mombasa Road KM 15',
                'latitude': '-1.3310',
                'longitude': '36.8610',
                'description': 'Unclear photo submitted by citizen',
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(r_sub.status_code, 201)
        rid = r_sub.get_json()['report_id']
        self.created_report_ids.append(rid)
        lead_hdr = {'Authorization': f'Bearer {self.lead_token}'}

        # Short reason rejected (400)
        r_short = self.client.post(
            f'/api/reviews/report/{rid}/professional-closure',
            headers=lead_hdr,
            json={'closure_outcome': 'unsuitable_image', 'reason': 'bad'},
        )
        self.assertEqual(r_short.status_code, 400)

        # Valid professional closure transitions to Resolved and preserves AI telemetry
        r_close = self.client.post(
            f'/api/reviews/report/{rid}/professional-closure',
            headers=lead_hdr,
            json={'closure_outcome': 'unsuitable_image', 'reason': 'Submitted frame is completely dark and unsuitable for assessment.'},
        )
        self.assertEqual(r_close.status_code, 200)
        self.assertEqual(r_close.get_json()['status'], 'Resolved')

        # Within 7 days: visible on default map
        pts_recent = self.client.get('/api/reports/map').get_json()['points']
        self.assertTrue(any(p['report_id'] == rid for p in pts_recent))

        # After 7 days: hidden from default operational map, but preserved in DB and explicit Resolved query
        old_iso = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
        rep_doc = db_service.find_one('infrastructure_reports', {'_id': rid})
        rep_doc['metadata']['resolved_at'] = old_iso
        db_service.update_one('infrastructure_reports', {'_id': rid}, {'metadata': rep_doc['metadata']})

        pts_default = self.client.get('/api/reports/map').get_json()['points']
        self.assertFalse(any(p['report_id'] == rid for p in pts_default))
        pts_resolved = self.client.get('/api/reports/map?status=Resolved').get_json()['points']
        self.assertTrue(any(p['report_id'] == rid for p in pts_resolved))
        self.assertIsNotNone(db_service.find_one('infrastructure_reports', {'_id': rid}))

    def test_05_fhwa_measurement_and_public_safe_map_popup_sync(self):
        """Verifies FHWA measurement updates report & public map popup without exposing PII or overwriting RVSI."""
        rid = self._submit_pothole_report('Ngong Road KM 9')
        lead_hdr = {'Authorization': f'Bearer {self.lead_token}'}
        self.client.post(f'/api/reviews/report/{rid}', headers=lead_hdr, json={'decision': 'Confirmed', 'target_status': 'Verified', 'notes': 'Private engineer note.'})

        r_meas = self.client.post(
            f'/api/reviews/report/{rid}/measurements',
            headers=lead_hdr,
            json={'defect_type': 'Pothole', 'max_depth': 55, 'depth_unit': 'mm', 'notes': 'Measured with straightedge.'},
        )
        self.assertIn(r_meas.status_code, (200, 201))

        # Public (unauthenticated) map request sees AI Preliminary + Professional FHWA severity, zero private notes
        pts = self.client.get('/api/reports/map').get_json()['points']
        pt = next((p for p in pts if p['report_id'] == rid), None)
        self.assertIsNotNone(pt)
        self.assertGreater(pt['rvsi_score'], 0.0)
        self.assertGreater(pt['confidence_score'], 0.0)
        prof = pt.get('professional_assessment') or {}
        self.assertEqual(prof.get('physical_severity'), 'High')
        self.assertEqual(prof.get('physical_standard'), 'FHWA_LTPP')
        self.assertNotIn('engineer_notes', pt)
        self.assertNotIn('Private engineer note', str(pt))

    def test_06_frontend_js_syntax_and_mobile_review_css_present(self):
        """Verifies all modified JS files parse cleanly and scoped mobile Defect Review CSS rules exist."""
        node_bin = shutil.which('node')
        if node_bin:
            for rel in (
                'frontend/js/api.js',
                'frontend/js/app.js',
                'frontend/js/dashboard.js',
                'frontend/js/map.js',
                'frontend/js/review.js',
                'frontend/js/submission.js',
            ):
                proc = subprocess.run([node_bin, '--check', str(REPO_ROOT / rel)], capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, f"JS syntax error in {rel}: {proc.stderr}")

        css = (REPO_ROOT / 'frontend' / 'css' / 'components.css').read_text(encoding='utf-8')
        self.assertIn('#view-review', css)
        self.assertIn('@media (max-width: 768px)', css)
        self.assertIn('@media (max-width: 430px)', css)
        self.assertIn('overflow-wrap: anywhere', css)


if __name__ == '__main__':
    unittest.main()
