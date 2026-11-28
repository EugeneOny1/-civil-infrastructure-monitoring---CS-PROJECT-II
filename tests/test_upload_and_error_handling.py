"""
Regression Tests for Production Image Upload Reliability and Error Handling.

Verifies:
1. Single selected image appears exactly once in multipart FormData (under 'images', no 'image' duplicate).
2. Multiple selected images each appear exactly once in multipart FormData.
3. Oversized total uploads (> 15.5 MB effective limit) are rejected client-side before submission.
4. Backend HTTP 413 Payload Too Large returns clean JSON without creating a report record.
5. Frontend handles HTTP 413 and non-JSON/HTML gateway errors (502/504/413) safely without SyntaxError.
6. Production HTTPS connection errors display a clean InfraVision message and NEVER reference localhost/port 5000/run.py.
7. Local development environments retain local Flask startup guidance.
8. Successful single-image and multi-image uploads via 'images' preserve original V2.1 (0.30 / 0.50) inference,
   defect classes, bounding boxes, confidence scores, RVSI, persistence, and Engineer review workflow.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / 'backend'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.database import db_service
from app.services.inference import inference_service


class TestProductionUploadAndErrorHandling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app('testing')
        cls.client = cls.app.test_client()
        cls.created_report_ids = []
        cls.fixtures_dir = REPO_ROOT / 'tests' / 'fixtures' / 'images'

        # Authenticate citizen and engineer against isolated testing store
        cls.citizen_token = cls._login('citizen@strathmore.edu', 'Citizen@123')
        cls.engineer_token = cls._login('engineer@kenha.go.ke', 'Engineer@123')
        assert cls.citizen_token, "Failed to authenticate seeded citizen test account"
        assert cls.engineer_token, "Failed to authenticate seeded engineer test account"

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
            try:
                db_service.delete_one('infrastructure_reports', {'_id': rid})
                db_service.delete_many('submitted_images', {'report_id': rid})
                db_service.delete_many('ai_assessments', {'report_id': rid})
            except Exception:
                pass

    def _run_node_assertion(self, js_code: str):
        node_bin = shutil.which('node')
        if not node_bin:
            self.skipTest('Node.js runtime not available in this environment')
        proc = subprocess.run(
            [node_bin, '-e', js_code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Node.js frontend assertion failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        return proc.stdout.strip()

    def test_01_frontend_js_syntax_valid(self):
        """Verifies modified frontend JS files parse cleanly with zero syntax errors."""
        node_bin = shutil.which('node')
        if not node_bin:
            self.skipTest('Node.js runtime not available')
        for rel in ('frontend/js/api.js', 'frontend/js/submission.js'):
            proc = subprocess.run(
                [node_bin, '--check', str(REPO_ROOT / rel)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"Syntax error in {rel}: {proc.stderr}")

    def test_02_single_and_multi_image_formdata_no_duplicates(self):
        """Verifies 1 image and 3 images each appear exactly once in multipart FormData under 'images'."""
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

class FakeFormData {
    constructor() { this.entries = []; }
    append(k, v) { this.entries.push([k, v]); }
}

let capturedFormData = null;
const toasts = [];
const elements = {
    infraType: { value: 'Road / Pavement' },
    defectLocation: { value: 'Uhuru Highway KM 4' },
    defectNotes: { value: 'Visible pavement distress' },
    btnSubmitAiAnalysis: { innerHTML: 'Analyze', disabled: false },
    btnViewTrackingAfterSubmit: { disabled: true },
};

const sandbox = {
    console,
    FormData: FakeFormData,
    document: {
        getElementById: (id) => elements[id] || null,
        querySelector: () => ({ value: 'same_defect' }),
    },
    window: {
        App: {
            currentUser: { id: 'u1', role: 'citizen' },
            showToast: (msg, isErr) => toasts.push({ msg, isErr: Boolean(isErr) }),
        },
        Api: {
            submitDefect: async (fd) => {
                capturedFormData = fd;
                return { mode: 'single', ai_assessment: null };
            },
        },
        DefectMap: {},
    },
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('frontend/js/submission.js', 'utf8'), sandbox);

(async () => {
    const sub = sandbox.window.Submission;
    sub.renderAssessmentResults = () => {};

    // Case 1: Single image
    const f1 = { name: 'photo1.jpg', size: 2 * 1024 * 1024, type: 'image/jpeg' };
    sub.selectedFiles = [f1];
    capturedFormData = null;
    await sub.processAiSubmission();
    assert(capturedFormData !== null, 'Expected submitDefect to be called for single image');
    const singleImages = capturedFormData.entries.filter(([k]) => k === 'images');
    const legacyImage = capturedFormData.entries.filter(([k]) => k === 'image');
    assert.strictEqual(singleImages.length, 1, 'Single image must appear exactly once under images');
    assert.strictEqual(legacyImage.length, 0, 'Duplicate legacy image field must not be appended');

    // Case 2: Multiple images (3 photos)
    const f2 = { name: 'photo2.jpg', size: 2 * 1024 * 1024, type: 'image/jpeg' };
    const f3 = { name: 'photo3.jpg', size: 2 * 1024 * 1024, type: 'image/jpeg' };
    sub.selectedFiles = [f1, f2, f3];
    capturedFormData = null;
    await sub.processAiSubmission();
    assert(capturedFormData !== null, 'Expected submitDefect to be called for multi-image');
    const multiImages = capturedFormData.entries.filter(([k]) => k === 'images');
    const multiLegacy = capturedFormData.entries.filter(([k]) => k === 'image');
    assert.strictEqual(multiImages.length, 3, 'All 3 images must appear exactly once under images');
    assert.strictEqual(multiLegacy.length, 0, 'Duplicate legacy image field must not be appended');

    // Case 3: Oversized total upload (> 15.5 MB effective limit) rejected before submitDefect
    const big1 = { name: 'big1.jpg', size: 9 * 1024 * 1024, type: 'image/jpeg' };
    const big2 = { name: 'big2.jpg', size: 8 * 1024 * 1024, type: 'image/jpeg' };
    sub.selectedFiles = [big1, big2];
    capturedFormData = null;
    toasts.length = 0;
    await sub.processAiSubmission();
    assert.strictEqual(capturedFormData, null, 'Oversized upload must be blocked before calling submitDefect');
    assert(toasts.some(t => t.isErr && t.msg.includes('15.5 MB')), 'Expected clear oversized upload toast');
    console.log('OK_SUBMISSION_TESTS');
})().catch((e) => { console.error(e); process.exit(1); });
"""
        out = self._run_node_assertion(js)
        self.assertIn('OK_SUBMISSION_TESTS', out)

    def test_03_production_and_local_error_handling_and_non_json_responses(self):
        """Verifies prod vs local connection messages, HTTP 413 handling, and HTML gateway errors."""
        js = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function loadApiForLocation(locationObj, fetchImpl) {
    const store = {};
    const sandbox = {
        console: { error: () => {}, log: () => {}, warn: () => {} },
        fetch: fetchImpl,
        URL,
        URLSearchParams,
        sessionStorage: {
            getItem: (k) => store[k] || null,
            setItem: (k, v) => { store[k] = String(v); },
            removeItem: (k) => { delete store[k]; },
        },
        localStorage: {
            getItem: () => null,
            setItem: () => {},
            removeItem: () => {},
        },
        window: { location: locationObj },
    };
    sandbox.globalThis = sandbox;
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync('frontend/js/api.js', 'utf8'), sandbox);
    return sandbox.window.Api;
}

(async () => {
    // 1. Production HTTPS connection error: MUST NOT mention Flask, port 5000, or run.py
    const prodApi = loadApiForLocation(
        { protocol: 'https:', hostname: 'infravision-12345.a.run.app', port: '' },
        async () => { throw new TypeError('Failed to fetch'); }
    );
    let prodErr = null;
    try {
        await prodApi.submitDefect({});
    } catch (e) {
        prodErr = e;
    }
    assert(prodErr, 'Expected production connection error');
    assert(!prodErr.message.includes('5000'), `Prod error leaked port 5000: ${prodErr.message}`);
    assert(!prodErr.message.includes('127.0.0.1'), `Prod error leaked 127.0.0.1: ${prodErr.message}`);
    assert(!prodErr.message.toLowerCase().includes('run.py'), `Prod error leaked run.py: ${prodErr.message}`);
    assert(prodErr.message.includes('Unable to connect to the InfraVision service'), `Unexpected prod msg: ${prodErr.message}`);

    // 2. Local development connection error: retains Flask port 5000 guidance
    const localApi = loadApiForLocation(
        { protocol: 'http:', hostname: '127.0.0.1', port: '5500' },
        async () => { throw new TypeError('Failed to fetch'); }
    );
    let localErr = null;
    try {
        await localApi.submitDefect({});
    } catch (e) {
        localErr = e;
    }
    assert(localErr && localErr.message.includes('http://127.0.0.1:5000'), 'Local dev should retain port 5000 guidance');

    // 3. HTTP 413 HTML response from proxy/Flask: handled cleanly without SyntaxError
    const api413 = loadApiForLocation(
        { protocol: 'https:', hostname: 'infravision-12345.a.run.app', port: '' },
        async () => ({
            ok: false,
            status: 413,
            statusText: 'Payload Too Large',
            headers: { get: () => 'text/html' },
            text: async () => '<html><body><h1>413 Request Entity Too Large</h1></body></html>',
        })
    );
    let err413 = null;
    try {
        await api413.submitDefect({});
    } catch (e) {
        err413 = e;
    }
    assert(err413 && err413.status === 413, 'Expected status 413 error');
    assert(err413.message.toLowerCase().includes('too large'), `Expected size message, got: ${err413.message}`);

    // 4. HTTP 504 HTML gateway timeout: handled cleanly without unhandled JSON parse exception
    const api504 = loadApiForLocation(
        { protocol: 'https:', hostname: 'infravision-12345.a.run.app', port: '' },
        async () => ({
            ok: false,
            status: 504,
            statusText: 'Gateway Timeout',
            headers: { get: () => 'text/html' },
            text: async () => '<html><body>504 Gateway Time-out</body></html>',
        })
    );
    let err504 = null;
    try {
        await api504.submitDefect({});
    } catch (e) {
        err504 = e;
    }
    assert(err504 && err504.status === 504, 'Expected status 504 error');
    assert(err504.message.toLowerCase().includes('timed out'), `Expected timeout message, got: ${err504.message}`);

    console.log('OK_API_ERROR_TESTS');
})().catch((e) => { console.error(e); process.exit(1); });
"""
        out = self._run_node_assertion(js)
        self.assertIn('OK_API_ERROR_TESTS', out)

    def test_04_backend_413_returns_json_and_creates_no_report(self):
        """Verifies unauthenticated requests remain 401 and authenticated HTTP 413 returns clean JSON without creating any report."""
        unauth_res = self.client.post(
            '/api/reports',
            data={'asset_type': 'Road / Pavement', 'location': 'Mombasa Road'},
            content_type='multipart/form-data',
        )
        self.assertEqual(unauth_res.status_code, 401)

        before_count = len(db_service.find('infrastructure_reports', {}))
        original_limit = self.app.config.get('MAX_CONTENT_LENGTH')
        try:
            # Temporarily tighten MAX_CONTENT_LENGTH in TestingConfig to verify 413 handler without allocating 17 MB
            self.app.config['MAX_CONTENT_LENGTH'] = 1024
            oversized_bytes = b'\xff\xd8\xff' + (b'A' * 4096)
            res = self.client.post(
                '/api/reports',
                headers={'Authorization': f'Bearer {self.citizen_token}'},
                data={
                    'images': (io.BytesIO(oversized_bytes), 'too_big.jpg'),
                    'asset_type': 'Road / Pavement',
                    'location': 'Mombasa Road',
                },
                content_type='multipart/form-data',
            )
            self.assertEqual(res.status_code, 413)
            data = res.get_json()
            self.assertIsNotNone(data, 'HTTP 413 response must be valid JSON')
            self.assertIn('error', data)
            self.assertIn('maximum request limit', data['error'].lower())
        finally:
            self.app.config['MAX_CONTENT_LENGTH'] = original_limit

        after_count = len(db_service.find('infrastructure_reports', {}))
        self.assertEqual(after_count, before_count, 'Oversized upload must not create a report record')

    def test_05_single_and_multi_image_upload_preserves_v21_rvsi_and_review(self):
        """Verifies single and multi-image uploads via 'images' preserve V2.1 (0.30/0.50), RVSI, and review."""
        self.assertEqual(inference_service.confidence_threshold, 0.30)
        self.assertEqual(inference_service.iou_threshold, 0.50)
        self.assertEqual(inference_service.model_version, 'ssd_mobilenet_v2_lr00015_step1500_v2_1')

        pothole_bytes = (self.fixtures_dir / 'seed_pothole.jpg').read_bytes()
        crack_bytes = (self.fixtures_dir / 'seed_crack.jpg').read_bytes()

        # Single-image submission using only 'images' (no duplicate 'image' field)
        res_single = self.client.post(
            '/api/reports',
            headers={'Authorization': f'Bearer {self.citizen_token}'},
            data={
                'images': (io.BytesIO(pothole_bytes), 'seed_pothole.jpg'),
                'asset_type': 'Road / Pavement',
                'location': 'Ngong Road KM 5',
                'description': 'Single image upload without duplicate field',
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(res_single.status_code, 201)
        single_body = res_single.get_json()
        rid = single_body['report_id']
        self.created_report_ids.append(rid)

        ai = single_body['ai_assessment']
        self.assertIn(ai['defect_class'], ('Crack', 'Pothole', 'Surface deterioration'))
        self.assertGreaterEqual(ai['confidence'], 0.30)
        self.assertGreater(len(ai['detections']), 0)
        self.assertIn('bounding_box', ai['detections'][0])
        self.assertGreater(ai['rvsi_score'], 0.0)
        self.assertEqual(len(single_body.get('images', [])), 1)

        # Multi-image submission using 'images'
        res_multi = self.client.post(
            '/api/reports',
            headers={'Authorization': f'Bearer {self.citizen_token}'},
            data={
                'images': [
                    (io.BytesIO(pothole_bytes), 'view1.jpg'),
                    (io.BytesIO(crack_bytes), 'view2.jpg'),
                ],
                'multi_image_mode': 'same_defect',
                'asset_type': 'Road / Pavement',
                'location': 'Waiyaki Way KM 3',
                'description': 'Multi-image upload verification',
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(res_multi.status_code, 201)
        multi_body = res_multi.get_json()
        self.created_report_ids.append(multi_body['report_id'])
        self.assertEqual(len(multi_body.get('images', [])), 2)
        self.assertGreater(multi_body['ai_assessment']['rvsi_score'], 0.0)

        # Professional Engineer review remains functional
        res_review = self.client.post(
            f'/api/reviews/report/{rid}',
            headers={'Authorization': f'Bearer {self.engineer_token}'},
            json={
                'decision': 'Confirmed',
                'target_status': 'Verified',
                'notes': 'Verified after upload reliability fix.',
            },
        )
        self.assertEqual(res_review.status_code, 200)
        self.assertEqual((res_review.get_json() or {}).get('status'), 'Verified')


if __name__ == '__main__':
    unittest.main()
