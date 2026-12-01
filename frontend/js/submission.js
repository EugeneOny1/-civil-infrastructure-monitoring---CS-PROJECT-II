/**
 * Submission Module - Citizen Defect Submission & AI Pre-Assessment (Figure 4.6)
 */
const Submission = {
    selectedFiles: [],
    lastAssessment: null,
    currentPreviewIndex: 0,
    observationLocations: {},
    activeLocationTarget: null,
    resultPhotos: [],
    currentCitizenResultIdx: 0,

    init() {
        this.bindEvents();
    },

    bindEvents() {
        const fileInput = document.getElementById('imageFileInput');
        const cameraInput = document.getElementById('cameraFileInput');
        const triggerBtn = document.getElementById('btnTriggerUpload');
        const cameraBtn = document.getElementById('btnTriggerCamera');
        const addMoreBtn = document.getElementById('btnAddMorePhotos');
        const addMoreCameraBtn = document.getElementById('btnAddMoreCamera');
        const dropzone = document.getElementById('uploadDropzone');
        const sampleBtn = document.getElementById('btnSamplePhoto');
        const submitAiBtn = document.getElementById('btnSubmitAiAnalysis');
        const resetBtn = document.getElementById('btnResetForm');
        const gpsBtn = document.getElementById('btnAutoGps');

        if (triggerBtn && fileInput) {
            triggerBtn.addEventListener('click', () => fileInput.click());
        }

        if (cameraBtn && cameraInput) {
            cameraBtn.addEventListener('click', () => cameraInput.click());
        }

        if (addMoreBtn && fileInput) {
            addMoreBtn.addEventListener('click', () => fileInput.click());
        }

        if (addMoreCameraBtn && cameraInput) {
            addMoreCameraBtn.addEventListener('click', () => cameraInput.click());
        }

        if (fileInput) {
            fileInput.addEventListener('change', (e) => {
                if (e.target.files && e.target.files.length > 0) {
                    this.handleFilesSelected(Array.from(e.target.files));
                    fileInput.value = '';
                }
            });
        }

        if (cameraInput) {
            cameraInput.addEventListener('change', (e) => {
                if (e.target.files && e.target.files.length > 0) {
                    this.handleFilesSelected(Array.from(e.target.files));
                    cameraInput.value = '';
                }
            });
        }

        // Drag & Drop Handling
        if (dropzone) {
            dropzone.addEventListener('dragover', (e) => {
                e.preventDefault();
                dropzone.classList.add('drag-active');
            });
            dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag-active'));
            dropzone.addEventListener('drop', (e) => {
                e.preventDefault();
                dropzone.classList.remove('drag-active');
                if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                    this.handleFilesSelected(Array.from(e.dataTransfer.files));
                }
            });
        }

        if (sampleBtn) {
            sampleBtn.addEventListener('click', () => this.loadSamplePhoto());
        }

        if (gpsBtn) {
            gpsBtn.addEventListener('click', () => this.openLocationPicker(null));
        }

        // Conditional Building Fields Toggle (Sections 8 & 10)
        const infraTypeSelect = document.getElementById('infraType');
        const buildingFloorsGroup = document.getElementById('buildingFloorsGroup');
        const floorsInput = document.getElementById('buildingFloorsInput');
        const floorsNotSureCheckbox = document.getElementById('buildingFloorsNotSure');

        if (infraTypeSelect && buildingFloorsGroup) {
            infraTypeSelect.addEventListener('change', () => {
                const isBuilding = infraTypeSelect.value.toLowerCase().includes('building');
                if (isBuilding) {
                    buildingFloorsGroup.classList.remove('hidden');
                    buildingFloorsGroup.style.display = 'block';
                } else {
                    buildingFloorsGroup.classList.add('hidden');
                    buildingFloorsGroup.style.display = 'none';
                    if (floorsInput) {
                        floorsInput.value = '';
                        floorsInput.disabled = false;
                    }
                    if (floorsNotSureCheckbox) floorsNotSureCheckbox.checked = false;
                }
            });
        }

        if (floorsNotSureCheckbox && floorsInput) {
            floorsNotSureCheckbox.addEventListener('change', () => {
                if (floorsNotSureCheckbox.checked) {
                    floorsInput.value = '';
                    floorsInput.disabled = true;
                } else {
                    floorsInput.disabled = false;
                }
            });
        }

        // Carousel navigation buttons for multi-image citizen results
        const prevCitizenBtn = document.getElementById('btnCitizenPrev');
        const nextCitizenBtn = document.getElementById('btnCitizenNext');
        if (prevCitizenBtn) {
            prevCitizenBtn.addEventListener('click', () => {
                if (!this.resultPhotos || this.resultPhotos.length <= 1) return;
                const nextIdx = (this.currentCitizenResultIdx - 1 + this.resultPhotos.length) % this.resultPhotos.length;
                this.selectCitizenResultPhoto(nextIdx);
            });
        }
        if (nextCitizenBtn) {
            nextCitizenBtn.addEventListener('click', () => {
                if (!this.resultPhotos || this.resultPhotos.length <= 1) return;
                const nextIdx = (this.currentCitizenResultIdx + 1) % this.resultPhotos.length;
                this.selectCitizenResultPhoto(nextIdx);
            });
        }

        const viewBatchBtn = document.getElementById('btnViewBatchInTracking');
        if (viewBatchBtn) {
            viewBatchBtn.addEventListener('click', () => {
                window.App?.navigateTo('view-tracking');
            });
        }

        // Multi-image relationship mode toggle
        const relRadios = document.querySelectorAll('input[name="multiImageRelationship"]');
        relRadios.forEach(radio => {
            radio.addEventListener('change', () => {
                this.updateMultiModeFormDisplay();
            });
        });

        const closePickerBtn = document.getElementById('btnCloseLocationPicker');
        const cancelPickerBtn = document.getElementById('btnCancelLocationPicker');
        const confirmPickerBtn = document.getElementById('btnConfirmLocationPicker');
        const currentLocBtn = document.getElementById('btnPickerCurrentLocation');
        const pickerModal = document.getElementById('locationPickerModal');

        if (closePickerBtn) closePickerBtn.addEventListener('click', () => this.closeLocationPicker());
        if (cancelPickerBtn) cancelPickerBtn.addEventListener('click', () => this.closeLocationPicker());
        if (confirmPickerBtn) confirmPickerBtn.addEventListener('click', () => this.confirmPickedLocation());

        if (currentLocBtn) {
            currentLocBtn.addEventListener('click', () => {
                if (navigator.geolocation) {
                    window.App?.showToast("Acquiring GPS location from device...");
                    navigator.geolocation.getCurrentPosition(
                        (position) => {
                            const lat = position.coords.latitude;
                            const lng = position.coords.longitude;
                            this.updatePickerPosition(lat, lng, true, true);
                            window.App?.showToast(`GPS acquired: ${lat.toFixed(4)}°, ${lng.toFixed(4)}°`);
                        },
                        (err) => {
                            console.warn("Geolocation warning:", err);
                            window.App?.showToast("Could not access device GPS. You can click on the map to place a pin.", true);
                        },
                        { timeout: 8000, enableHighAccuracy: true }
                    );
                } else {
                    window.App?.showToast("Geolocation not supported by browser. Enter location manually.", true);
                }
            });
        }

        if (pickerModal) {
            pickerModal.addEventListener('click', (e) => {
                if (e.target === pickerModal) this.closeLocationPicker();
            });
        }

        if (submitAiBtn) {
            submitAiBtn.addEventListener('click', () => this.processAiSubmission());
        }

        if (resetBtn) {
            resetBtn.addEventListener('click', () => this.resetAllState(false));
        }
    },

    resetAllState(silent = true) {
        this.clearFiles();
        this.selectedCoordinates = null;
        this.tempCoordinates = null;
        this.observationLocations = {};
        this.activeLocationTarget = null;
        this.locationPickerCallback = null;
        this.resultPhotos = [];
        this.currentCitizenResultIdx = 0;

        const taggedBtn = document.getElementById('btnAutoGps');
        if (taggedBtn) taggedBtn.classList.remove('tagged');
        const taggedText = document.getElementById('btnAutoGpsText');
        if (taggedText) taggedText.innerHTML = "<i class='bx bx-map-pin'></i> Tag Location";
        const summaryInput = document.getElementById('pickerLocationSummary');
        if (summaryInput) {
            summaryInput.value = '';
            delete summaryInput.dataset.autofilled;
        }

        const locEl = document.getElementById('defectLocation');
        if (locEl) locEl.value = '';
        const notesEl = document.getElementById('defectNotes');
        if (notesEl) notesEl.value = '';
        const clsEl = document.getElementById('resDefectClass');
        if (clsEl) clsEl.textContent = '—';
        const addRow = document.getElementById('resAdditionalClassesRow');
        if (addRow) addRow.classList.add('hidden');
        const addEl = document.getElementById('resAdditionalClasses');
        if (addEl) addEl.textContent = '—';
        const confEl = document.getElementById('resConfidence');
        if (confEl) confEl.textContent = '—';
        const sevEl = document.getElementById('resSeverity');
        if (sevEl) {
            sevEl.textContent = '—';
            sevEl.className = 'severity-pill';
        }
        const areaEl = document.getElementById('resAreaRatio');
        if (areaEl) areaEl.textContent = '—';

        const badgeList = document.getElementById('multiDetectionsList');
        if (badgeList) badgeList.innerHTML = '';

        const placeholder = document.getElementById('canvasPlaceholder');
        if (placeholder) placeholder.classList.remove('hidden');

        const canvas = document.getElementById('detectionCanvas');
        if (canvas) {
            const ctx = canvas.getContext('2d');
            if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
        }

        const banner = document.getElementById('unusualDefectBanner');
        if (banner) banner.classList.add('hidden');

        const obsContainer = document.getElementById('multiDefectObservationsContainer');
        if (obsContainer) {
            obsContainer.classList.add('hidden');
            obsContainer.innerHTML = '';
        }

        const combinedCard = document.getElementById('combinedMultiViewCard');
        if (combinedCard) combinedCard.classList.add('hidden');

        const batchCard = document.getElementById('batchCompletionCard');
        if (batchCard) batchCard.classList.add('hidden');

        const carouselNav = document.getElementById('citizenCarouselNav');
        if (carouselNav) carouselNav.classList.add('hidden');

        const galleryStrip = document.getElementById('citizenImageGalleryStrip');
        if (galleryStrip) {
            galleryStrip.classList.add('hidden');
            galleryStrip.style.display = 'none';
        }

        const trackBtn = document.getElementById('btnViewTrackingAfterSubmit');
        if (trackBtn) trackBtn.disabled = true;

        if (!silent) {
            window.App?.showToast("Ready for new defect submission.");
        }
    },

    openLocationPickerForCallback({ latitude = null, longitude = null, location = '', onConfirm = null } = {}) {
        this.locationPickerCallback = typeof onConfirm === 'function' ? onConfirm : null;
        this.activeLocationTarget = 'callback';
        const modal = document.getElementById('locationPickerModal');
        if (!modal) return;
        modal.style.zIndex = '2200';
        modal.classList.add('active');

        const hasValidCoords = latitude !== null && latitude !== undefined && !Number.isNaN(Number(latitude))
            && longitude !== null && longitude !== undefined && !Number.isNaN(Number(longitude));
        const initialLat = hasValidCoords ? Number(latitude) : -1.286389;
        const initialLng = hasValidCoords ? Number(longitude) : 36.817223;
        this.tempCoordinates = { latitude: initialLat, longitude: initialLng };

        const summaryInput = document.getElementById('pickerLocationSummary');
        if (summaryInput) {
            summaryInput.value = location || '';
            delete summaryInput.dataset.autofilled;
        }

        setTimeout(() => {
            if (!this.pickerMap) {
                this.initPickerMap(initialLat, initialLng);
            } else {
                this.pickerMap.invalidateSize();
                this.updatePickerPosition(initialLat, initialLng, true, false);
            }
        }, 120);
    },

    openLocationPicker(targetIdx = null) {
        this.activeLocationTarget = targetIdx;
        const modal = document.getElementById('locationPickerModal');
        if (!modal) return;
        modal.classList.add('active');

        // Initial coordinates: observation-specific, primary selectedCoordinates, or Nairobi fallback
        let initialLat, initialLng;
        if (typeof targetIdx === 'number' && this.observationLocations[targetIdx]?.latitude) {
            initialLat = this.observationLocations[targetIdx].latitude;
            initialLng = this.observationLocations[targetIdx].longitude;
        } else {
            initialLat = this.selectedCoordinates?.latitude ?? -1.286389;
            initialLng = this.selectedCoordinates?.longitude ?? 36.817223;
        }
        this.tempCoordinates = { latitude: initialLat, longitude: initialLng };

        const summaryInput = document.getElementById('pickerLocationSummary');
        if (summaryInput) {
            if (typeof targetIdx === 'number' && this.observationLocations[targetIdx]?.location) {
                summaryInput.value = this.observationLocations[targetIdx].location;
            } else {
                const locInput = document.getElementById('defectLocation');
                if (locInput && locInput.value.trim()) {
                    summaryInput.value = locInput.value.trim();
                } else {
                    summaryInput.value = '';
                }
            }
        }

        // Initialize or invalidate picker map
        setTimeout(() => {
            if (!this.pickerMap) {
                this.initPickerMap(initialLat, initialLng);
            } else {
                this.pickerMap.invalidateSize();
                this.updatePickerPosition(initialLat, initialLng, true, false);
            }

            // If user has not tagged yet, attempt browser geolocation politely
            if (!this.selectedCoordinates && navigator.geolocation) {
                navigator.geolocation.getCurrentPosition(
                    (pos) => {
                        this.updatePickerPosition(pos.coords.latitude, pos.coords.longitude, true, true);
                        window.App?.showToast("Device coordinates acquired.");
                    },
                    (err) => {
                        console.warn("[LocationPicker] Browser geolocation not granted:", err.message);
                    },
                    { timeout: 7000, enableHighAccuracy: true }
                );
            }
        }, 120);
    },

    closeLocationPicker() {
        const modal = document.getElementById('locationPickerModal');
        if (modal) {
            modal.classList.remove('active');
            modal.style.zIndex = '';
        }
        this.locationPickerCallback = null;
    },

    initPickerMap(lat, lng) {
        const container = document.getElementById('pickerMapContainer');
        if (!container || typeof L === 'undefined') return;

        this.pickerMap = L.map(container, {
            center: [lat, lng],
            zoom: 14,
            zoomControl: true
        });

        L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
            maxZoom: 19,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors'
        }).addTo(this.pickerMap);

        const customPinIcon = L.divIcon({
            className: 'picker-pin-wrapper',
            html: `
                <div style="position:relative; width:30px; height:38px; cursor:grab;">
                    <svg viewBox="0 0 30 38" width="30" height="38" style="filter: drop-shadow(0 2px 4px rgba(0,0,0,0.4));">
                        <path d="M15 0C6.7 0 0 6.7 0 15c0 10.5 15 23 15 23s15-12.5 15-23c0-8.3-6.7-15-15-15z" fill="#0071e3"/>
                        <circle cx="15" cy="14" r="5" fill="#ffffff"/>
                    </svg>
                </div>
            `,
            iconSize: [30, 38],
            iconAnchor: [15, 38]
        });

        this.pickerMarker = L.marker([lat, lng], {
            draggable: true,
            icon: customPinIcon
        }).addTo(this.pickerMap);

        this.pickerMarker.on('dragend', (e) => {
            const pos = e.target.getLatLng();
            this.updatePickerPosition(pos.lat, pos.lng, false, true);
        });

        this.pickerMap.on('click', (e) => {
            this.updatePickerPosition(e.latlng.lat, e.latlng.lng, false, true);
        });

        this.updatePickerCoordsBadge(lat, lng);
    },

    updatePickerPosition(lat, lng, shouldPan = true, reverseGeocode = true) {
        this.tempCoordinates = { latitude: lat, longitude: lng };
        if (this.pickerMarker) {
            this.pickerMarker.setLatLng([lat, lng]);
        }
        if (shouldPan && this.pickerMap) {
            this.pickerMap.setView([lat, lng], Math.max(this.pickerMap.getZoom(), 14));
        }
        this.updatePickerCoordsBadge(lat, lng);

        if (reverseGeocode) {
            this.reverseGeocodeCoordinates(lat, lng);
        }
    },

    updatePickerCoordsBadge(lat, lng) {
        const badge = document.getElementById('pickerCoordsDisplay');
        if (badge) {
            badge.textContent = `Lat: ${lat.toFixed(5)}, Lng: ${lng.toFixed(5)}`;
        }
    },

    reverseGeocodeCoordinates(lat, lng) {
        if (this.reverseGeocodeTimeout) {
            clearTimeout(this.reverseGeocodeTimeout);
        }
        this.reverseGeocodeTimeout = setTimeout(async () => {
            try {
                const url = `https://nominatim.openstreetmap.org/reverse?format=json&lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lng)}&zoom=17&addressdetails=1`;
                const resp = await fetch(url, {
                    headers: { 'Accept-Language': 'en' }
                });
                if (resp.ok) {
                    const data = await resp.json();
                    const addr = data.address || {};
                    const road = addr.road || addr.pedestrian || addr.suburb || addr.neighbourhood || addr.city || '';
                    const summary = document.getElementById('pickerLocationSummary');
                    if (summary && road && (!summary.value || summary.dataset.autofilled === 'true')) {
                        summary.value = road + (addr.city ? `, ${addr.city}` : '');
                        summary.dataset.autofilled = 'true';
                    }
                }
            } catch (e) {
                // Ignore geocoding network errors gracefully
            }
        }, 600);
    },

    confirmPickedLocation() {
        if (!this.tempCoordinates) {
            window.App?.showToast("Please place a pin on the map first.", true);
            return;
        }

        const summaryInput = document.getElementById('pickerLocationSummary');
        const summaryText = summaryInput ? summaryInput.value.trim() : '';

        if (this.activeLocationTarget === 'callback' && typeof this.locationPickerCallback === 'function') {
            const cb = this.locationPickerCallback;
            const coords = {
                latitude: this.tempCoordinates.latitude,
                longitude: this.tempCoordinates.longitude,
            };
            this.closeLocationPicker();
            cb(coords);
            return;
        }

        if (typeof this.activeLocationTarget === 'number') {
            const idx = this.activeLocationTarget;
            const coords = {
                latitude: this.tempCoordinates.latitude,
                longitude: this.tempCoordinates.longitude
            };
            const locName = summaryText || `Observation #${idx + 1} [${coords.latitude.toFixed(5)}°, ${coords.longitude.toFixed(5)}°]`;

            if (!this.observationLocations[idx]) this.observationLocations[idx] = {};
            this.observationLocations[idx].latitude = coords.latitude;
            this.observationLocations[idx].longitude = coords.longitude;
            this.observationLocations[idx].location = locName;

            const obsLocInput = document.getElementById(`obsLocation_${idx}`);
            if (obsLocInput) obsLocInput.value = locName;

            const obsTagBtn = document.getElementById(`btnTagLocationObs_${idx}`);
            if (obsTagBtn) {
                obsTagBtn.classList.add('tagged');
                obsTagBtn.innerHTML = `<i class='bx bx-check-circle'></i> Tagged (${coords.latitude.toFixed(4)}°, ${coords.longitude.toFixed(4)}°)`;
            }

            // If observation 0 and primary coordinates not set, sync to primary
            if (idx === 0 && !this.selectedCoordinates) {
                this.selectedCoordinates = coords;
                const primaryLoc = document.getElementById('defectLocation');
                if (primaryLoc && !primaryLoc.value.trim()) primaryLoc.value = locName;
            }

            this.closeLocationPicker();
            window.App?.showToast(`Observation #${idx + 1} coordinates confirmed: ${coords.latitude.toFixed(4)}°, ${coords.longitude.toFixed(4)}°`);
            return;
        }

        this.selectedCoordinates = {
            latitude: this.tempCoordinates.latitude,
            longitude: this.tempCoordinates.longitude
        };

        const locInput = document.getElementById('defectLocation');

        if (summaryText) {
            locInput.value = summaryText;
        } else if (!locInput.value.trim()) {
            locInput.value = `Location [${this.selectedCoordinates.latitude.toFixed(5)}°, ${this.selectedCoordinates.longitude.toFixed(5)}°]`;
        }

        const gpsBtn = document.getElementById('btnAutoGps');
        const gpsBtnText = document.getElementById('btnAutoGpsText');
        if (gpsBtn) {
            gpsBtn.classList.add('tagged');
            gpsBtn.title = "Defect coordinates tagged. Click to re-position.";
        }
        if (gpsBtnText) {
            gpsBtnText.innerHTML = `<i class='bx bx-check-circle'></i> Tagged (${this.selectedCoordinates.latitude.toFixed(4)}°, ${this.selectedCoordinates.longitude.toFixed(4)}°)`;
        }

        this.closeLocationPicker();
        window.App?.showToast(`Defect coordinates confirmed: ${this.selectedCoordinates.latitude.toFixed(4)}°, ${this.selectedCoordinates.longitude.toFixed(4)}°`);
    },

    MAX_TOTAL_UPLOAD_BYTES: 16 * 1024 * 1024,
    MULTIPART_OVERHEAD_RESERVE_BYTES: 512 * 1024,

    validateTotalUploadSize(files) {
        const list = Array.isArray(files) ? files : [];
        const totalBytes = list.reduce((sum, f) => sum + (Number(f?.size) || 0), 0);
        const effectiveLimit = this.MAX_TOTAL_UPLOAD_BYTES - this.MULTIPART_OVERHEAD_RESERVE_BYTES;
        if (totalBytes > effectiveLimit) {
            const totalMb = (totalBytes / (1024 * 1024)).toFixed(1);
            const maxMb = (effectiveLimit / (1024 * 1024)).toFixed(1);
            return {
                valid: false,
                totalBytes,
                maxBytes: effectiveLimit,
                message: `Selected photos total ${totalMb} MB, exceeding the ${maxMb} MB upload limit (16 MB max including form data). Please remove or resize a photo.`
            };
        }
        return { valid: true, totalBytes, maxBytes: effectiveLimit, message: '' };
    },

    handleFilesSelected(files) {
        if (!files || files.length === 0) return;

        const effectiveLimit = this.MAX_TOTAL_UPLOAD_BYTES - this.MULTIPART_OVERHEAD_RESERVE_BYTES;
        const maxMbLabel = (effectiveLimit / (1024 * 1024)).toFixed(1);

        // Filter valid images within per-upload size budget
        const validImages = files.filter(f => {
            const isImg = f.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(f.name);
            const validSize = f.size <= effectiveLimit;
            if (!isImg) window.App?.showToast(`File "${f.name}" is not a supported image format.`, true);
            if (!validSize) window.App?.showToast(`File "${f.name}" exceeds the ${maxMbLabel} MB upload size limit.`, true);
            return isImg && validSize;
        });

        if (validImages.length === 0) return;

        const currentCount = this.selectedFiles.length;
        const availableSlots = 3 - currentCount;

        if (availableSlots <= 0) {
            window.App?.showToast("Maximum of 3 photos reached. Remove a photo to add a different one.", true);
            return;
        }

        if (validImages.length > availableSlots) {
            window.App?.showToast(`You may upload up to 3 photos of the same defect. Adding first ${availableSlots} selected photo(s).`, true);
        }

        const toAdd = validImages.slice(0, availableSlots);
        const candidateFiles = this.selectedFiles.concat(toAdd);
        const sizeCheck = this.validateTotalUploadSize(candidateFiles);
        if (!sizeCheck.valid) {
            window.App?.showToast(sizeCheck.message, true);
            return;
        }

        this.selectedFiles = candidateFiles;
        this.renderImagePreviews();
    },

    renderImagePreviews() {
        const badge = document.getElementById('imageCountBadge');
        const prompt = document.getElementById('dropzonePrompt');
        const grid = document.getElementById('multiPreviewGrid');
        const addRow = document.getElementById('multiAddRow');

        const count = this.selectedFiles.length;
        if (badge) {
            badge.textContent = `${count} / 3 photos`;
        }

        if (count === 0) {
            if (prompt) prompt.classList.remove('hidden');
            if (grid) {
                grid.classList.add('hidden');
                grid.innerHTML = '';
            }
            if (addRow) addRow.classList.add('hidden');
            this.updateMultiModeFormDisplay();
            return;
        }

        if (prompt) prompt.classList.add('hidden');
        if (grid) {
            grid.classList.remove('hidden');
            grid.innerHTML = '';

            this.selectedFiles.forEach((file, idx) => {
                const card = document.createElement('div');
                card.className = 'preview-card';

                const img = document.createElement('img');
                img.alt = `Angle #${idx + 1}`;
                const objectUrl = URL.createObjectURL(file);
                img.src = objectUrl;

                const badgeEl = document.createElement('div');
                badgeEl.className = 'preview-card-badge';
                badgeEl.textContent = `Photo #${idx + 1}`;

                const actions = document.createElement('div');
                actions.className = 'preview-card-actions';

                const removeBtn = document.createElement('button');
                removeBtn.type = 'button';
                removeBtn.className = 'btn-card-remove';
                removeBtn.innerHTML = "<i class='bx bx-trash'></i> Remove";
                removeBtn.title = 'Remove this photo';
                removeBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    this.removeFile(idx);
                });

                actions.appendChild(removeBtn);
                card.appendChild(img);
                card.appendChild(badgeEl);
                card.appendChild(actions);
                grid.appendChild(card);
            });
        }

        if (addRow) {
            if (count < 3) {
                addRow.classList.remove('hidden');
            } else {
                addRow.classList.add('hidden');
            }
        }

        const relGroup = document.getElementById('multiImageRelationshipGroup');
        if (relGroup) {
            relGroup.classList.toggle('hidden', count <= 1);
        }

        this.updateMultiModeFormDisplay();
    },

    updateMultiModeFormDisplay() {
        const obsContainer = document.getElementById('multiDefectObservationsContainer');
        if (!obsContainer) return;

        const count = this.selectedFiles.length;
        const isMultiDefect = count > 1 && (document.querySelector('input[name="multiImageRelationship"]:checked')?.value === 'multi_defect');

        if (!isMultiDefect) {
            obsContainer.classList.add('hidden');
            obsContainer.innerHTML = '';
            return;
        }

        obsContainer.classList.remove('hidden');
        this.renderObservationCards(obsContainer);
    },

    renderObservationCards(container) {
        container.innerHTML = `
            <div style="margin-bottom: 0.75rem; border-bottom: 1px solid #334155; padding-bottom: 0.5rem;">
                <span style="font-size: 0.82rem; font-weight: 700; color: #38bdf8; text-transform: uppercase; letter-spacing: 0.05em;">
                    <i class='bx bx-map-pin'></i> Corridor Observations (${this.selectedFiles.length} Locations)
                </span>
                <p style="font-size: 0.76rem; color: #94a3b8; margin: 0.25rem 0 0 0;">
                    Specify the road location or GPS pin for each distinct defect photograph along your corridor route.
                </p>
            </div>
            <div id="observationCardsList" style="display: flex; flex-direction: column; gap: 0.75rem;"></div>
        `;

        const list = container.querySelector('#observationCardsList');
        this.selectedFiles.forEach((file, idx) => {
            const card = document.createElement('div');
            card.className = 'observation-card';
            card.style.cssText = 'background: #0f172a; border: 1px solid #334155; border-radius: 6px; padding: 0.75rem; display: flex; gap: 0.75rem; align-items: flex-start;';

            const objectUrl = URL.createObjectURL(file);
            const existingLoc = this.observationLocations[idx]?.location || '';
            const hasCoords = Boolean(this.observationLocations[idx]?.latitude);
            const coordsLabel = hasCoords
                ? `Tagged (${this.observationLocations[idx].latitude.toFixed(4)}°, ${this.observationLocations[idx].longitude.toFixed(4)}°)`
                : 'Tag Location';

            card.innerHTML = `
                <div style="width: 72px; height: 72px; border-radius: 4px; overflow: hidden; background: #1e293b; flex-shrink: 0;">
                    <img src="${objectUrl}" alt="Observation #${idx + 1}" style="width: 100%; height: 100%; object-fit: cover;">
                </div>
                <div style="flex: 1; display: flex; flex-direction: column; gap: 0.4rem;">
                    <div style="display: flex; justify-content: space-between; align-items: center;">
                        <span style="font-size: 0.8rem; font-weight: 700; color: #f1f5f9;">Observation #${idx + 1}</span>
                        <button type="button" class="btn-micro ${hasCoords ? 'tagged' : 'btn-secondary'}" id="btnTagLocationObs_${idx}" style="font-size: 0.72rem; padding: 2px 8px;">
                            <i class='bx ${hasCoords ? 'bx-check-circle' : 'bx-map-pin'}'></i> ${coordsLabel}
                        </button>
                    </div>
                    <input type="text" id="obsLocation_${idx}" class="form-input" style="font-size: 0.78rem; padding: 0.35rem 0.5rem;" placeholder="Road / Street location for photo #${idx + 1}..." value="${existingLoc}">
                    <textarea id="obsNote_${idx}" class="form-input" rows="1" style="font-size: 0.75rem; padding: 0.3rem 0.5rem; resize: vertical;" placeholder="Optional notes for this observation...">${this.observationLocations[idx]?.description || ''}</textarea>
                </div>
            `;

            const tagBtn = card.querySelector(`#btnTagLocationObs_${idx}`);
            tagBtn.addEventListener('click', () => {
                this.openLocationPicker(idx);
            });

            const locInput = card.querySelector(`#obsLocation_${idx}`);
            locInput.addEventListener('input', (e) => {
                if (!this.observationLocations[idx]) this.observationLocations[idx] = {};
                this.observationLocations[idx].location = e.target.value.trim();
            });

            const noteInput = card.querySelector(`#obsNote_${idx}`);
            noteInput.addEventListener('input', (e) => {
                if (!this.observationLocations[idx]) this.observationLocations[idx] = {};
                this.observationLocations[idx].description = e.target.value.trim();
            });

            list.appendChild(card);
        });
    },

    removeFile(index) {
        if (index >= 0 && index < this.selectedFiles.length) {
            this.selectedFiles.splice(index, 1);
            this.renderImagePreviews();
            window.App?.showToast("Photo removed.");
        }
    },

    clearFiles() {
        this.selectedFiles = [];
        const fileInput = document.getElementById('imageFileInput');
        if (fileInput) fileInput.value = '';
        this.renderImagePreviews();
    },

    loadSamplePhoto() {
        const canvas = document.createElement('canvas');
        canvas.width = 640;
        canvas.height = 480;
        const ctx = canvas.getContext('2d');

        // Asphalt road texture
        ctx.fillStyle = '#2b2e38';
        ctx.fillRect(0, 0, 640, 480);

        // Road lane marking
        ctx.strokeStyle = '#e2b024';
        ctx.lineWidth = 12;
        ctx.setLineDash([40, 30]);
        ctx.beginPath();
        ctx.moveTo(320, 0);
        ctx.lineTo(320, 480);
        ctx.stroke();
        ctx.setLineDash([]);

        // Defect cavity texture (Pothole representation)
        ctx.fillStyle = '#14161b';
        ctx.beginPath();
        ctx.ellipse(320, 240, 110, 65, Math.PI / 12, 0, 2 * Math.PI);
        ctx.fill();
        ctx.strokeStyle = '#0a0a0c';
        ctx.lineWidth = 5;
        ctx.stroke();

        // Radiating surface distress fractures
        ctx.strokeStyle = '#1a1c22';
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(220, 240);
        ctx.lineTo(130, 260);
        ctx.lineTo(90, 310);
        ctx.moveTo(420, 230);
        ctx.lineTo(510, 210);
        ctx.lineTo(560, 180);
        ctx.stroke();

        canvas.toBlob((blob) => {
            const count = this.selectedFiles.length + 1;
            const file = new File([blob], `sample_pavement_defect_${count}.jpg`, { type: "image/jpeg" });
            this.handleFilesSelected([file]);
            window.App.showToast(`Demonstration infrastructure defect photo #${count} loaded.`);
        }, 'image/jpeg');
    },

    async processAiSubmission() {
        if (!this.selectedFiles || this.selectedFiles.length === 0) {
            window.App.showToast("Please upload at least 1 defect photograph (up to 3 photos allowed).", true);
            return;
        }

        if (this.selectedFiles.length > 3) {
            window.App.showToast("Maximum of 3 photos allowed per report.", true);
            return;
        }

        // Require citizen login
        if (!window.App.currentUser) {
            window.App.showToast("Please sign in or register to submit a defect report.", true);
            window.App.showAuthView('login');
            return;
        }

        const infraType = document.getElementById('infraType').value;
        const location = document.getElementById('defectLocation').value.trim();
        const notes = document.getElementById('defectNotes').value.trim();

        if (!location) {
            window.App.showToast("Defect location is required.", true);
            return;
        }

        const isValidCoordPair = (coords) => {
            if (!coords) return false;
            const lat = Number(coords.latitude);
            const lng = Number(coords.longitude);
            return Number.isFinite(lat) && Number.isFinite(lng) &&
                lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180 &&
                !(lat === 0 && lng === 0);
        };

        const activeRelChoice = this.selectedFiles.length > 1
            ? (document.querySelector('input[name="multiImageRelationship"]:checked')?.value || 'same_defect')
            : 'single';

        if (activeRelChoice === 'multi_defect') {
            const missingObsIndex = this.selectedFiles.findIndex((_, idx) => {
                const obsCoords = this.observationLocations[idx];
                return !isValidCoordPair(obsCoords) && !isValidCoordPair(this.selectedCoordinates);
            });
            if (missingObsIndex !== -1) {
                window.App.showToast(`Please tag geographic coordinates on the map for Photo ${missingObsIndex + 1} (or tag a shared location) before submitting.`, true);
                return;
            }
        } else if (!isValidCoordPair(this.selectedCoordinates)) {
            window.App.showToast("Please tag the exact geographic location on the map using 'Tag Location' before submitting.", true);
            return;
        }

        const sizeCheck = this.validateTotalUploadSize(this.selectedFiles);
        if (!sizeCheck.valid) {
            window.App.showToast(sizeCheck.message, true);
            return;
        }

        const formData = new FormData();
        this.selectedFiles.forEach(file => {
            formData.append('images', file);
        });
        formData.append('asset_type', infraType);
        formData.append('location', location);
        formData.append('description', notes);

        // Building floors validation & persistence
        if (infraType.toLowerCase().includes('building')) {
            const floorsNotSure = document.getElementById('buildingFloorsNotSure')?.checked;
            const floorsVal = document.getElementById('buildingFloorsInput')?.value.trim();
            if (floorsNotSure) {
                formData.append('building_floors_mode', 'not_sure');
            } else if (floorsVal) {
                const num = parseInt(floorsVal, 10);
                if (isNaN(num) || num <= 0) {
                    window.App.showToast("Number of floors must be a positive whole number greater than 0.", true);
                    return;
                }
                formData.append('building_floors', String(num));
                formData.append('building_floors_mode', 'known');
            }
        }

        if (this.selectedFiles.length > 1) {
            const relChoice = document.querySelector('input[name="multiImageRelationship"]:checked')?.value || 'same_defect';
            formData.append('multi_image_mode', relChoice);

            if (relChoice === 'multi_defect') {
                this.selectedFiles.forEach((file, idx) => {
                    const obsLoc = document.getElementById(`obsLocation_${idx}`)?.value.trim() || location;
                    formData.append(`location_${idx}`, obsLoc);

                    const obsCoords = this.observationLocations[idx];
                    if (obsCoords?.latitude && obsCoords?.longitude) {
                        formData.append(`latitude_${idx}`, obsCoords.latitude);
                        formData.append(`longitude_${idx}`, obsCoords.longitude);
                    } else if (this.selectedCoordinates) {
                        formData.append(`latitude_${idx}`, this.selectedCoordinates.latitude);
                        formData.append(`longitude_${idx}`, this.selectedCoordinates.longitude);
                    }

                    const obsNote = document.getElementById(`obsNote_${idx}`)?.value.trim() || notes;
                    if (obsNote) {
                        formData.append(`description_${idx}`, obsNote);
                    }
                });
            }
        }

        if (this.selectedCoordinates) {
            formData.append('latitude', this.selectedCoordinates.latitude);
            formData.append('longitude', this.selectedCoordinates.longitude);
        }

        const btn = document.getElementById('btnSubmitAiAnalysis');
        const originalText = btn.innerHTML;
        btn.innerHTML = `<i class='bx bx-loader-alt bx-spin'></i> Analyzing ${this.selectedFiles.length} photo(s) with SSD-MobileNetV2...`;
        btn.disabled = true;

        try {
            const data = await window.Api.submitDefect(formData);
            this.lastAssessment = data;

            if (data.mode === 'batch') {
                this.renderBatchCompletion(data);
                window.App?.showToast(`Successfully registered ${data.reports?.length || 3} independent corridor defect reports.`);
            } else {
                this.renderAssessmentResults(data);
                window.App?.showToast("Defect analyzed and report recorded successfully.");
            }

            document.getElementById('btnViewTrackingAfterSubmit').disabled = false;

            // Invalidate live state across tracking and map views
            if (window.App?.loadTrackingData) window.App.loadTrackingData();
            if (window.DefectMap?.loadMapData) window.DefectMap.loadMapData();
        } catch (err) {
            console.error("Submission failed:", err);
            window.App.showToast(err.message || "Failed to submit defect report.", true);
        } finally {
            btn.innerHTML = originalText;
            btn.disabled = false;
        }
    },

    renderAssessmentResults(data) {
        // Hide batch card if previously shown
        const batchCard = document.getElementById('batchCompletionCard');
        if (batchCard) batchCard.classList.add('hidden');

        const ai = data.ai_assessment;
        if (!ai) return;

        // Build this.resultPhotos list for carousel navigation
        const imgs = (data.images && data.images.length > 0) ? data.images : (data.image ? [data.image] : []);
        const asses = (data.ai_assessments && data.ai_assessments.length > 0) ? data.ai_assessments : (ai ? [ai] : []);

        this.resultPhotos = imgs.map((img, i) => ({
            image: img,
            assessment: asses[i] || asses[0] || ai
        }));

        if (this.resultPhotos.length === 0 && (data.image || ai)) {
            this.resultPhotos = [{ image: data.image || { url: '' }, assessment: ai }];
        }

        const carouselNav = document.getElementById('citizenCarouselNav');
        const strip = document.getElementById('citizenImageGalleryStrip');
        const dots = document.getElementById('citizenPaginationDots');

        if (this.resultPhotos.length > 1) {
            if (carouselNav) carouselNav.classList.remove('hidden');
            if (strip) {
                strip.classList.remove('hidden');
                strip.style.display = 'flex';
            }
            if (dots) {
                dots.innerHTML = this.resultPhotos.map((_, idx) => `
                    <span class="citizen-dot" data-idx="${idx}" style="display:inline-block; width:${idx === 0 ? '16px' : '6px'}; height:6px; border-radius:3px; background:${idx === 0 ? '#38bdf8' : '#475569'}; transition:all 0.2s ease; cursor:pointer;"></span>
                `).join('');

                dots.querySelectorAll('.citizen-dot').forEach(d => {
                    d.addEventListener('click', (e) => {
                        const idx = parseInt(e.currentTarget.getAttribute('data-idx'), 10);
                        this.selectCitizenResultPhoto(idx);
                    });
                });
            }
        } else {
            if (carouselNav) carouselNav.classList.add('hidden');
            if (strip) {
                strip.classList.add('hidden');
                strip.style.display = 'none';
            }
        }

        // Render Combined Multi-View Assessment Card (Report-Level Evidence Aggregation)
        const combinedData = data.combined_multi_view_assessment || data.report?.metadata?.combined_multi_view_assessment;
        const combinedCard = document.getElementById('combinedMultiViewCard');
        if (combinedCard) {
            const hasClasses = (combinedData?.class_assessments && combinedData.class_assessments.length > 0)
                || (combinedData?.combined_classes && combinedData.combined_classes.length > 0)
                || (combinedData?.detected_classes && combinedData.detected_classes.length > 0);
            if (combinedData && (this.resultPhotos.length > 1 || hasClasses)) {
                combinedCard.classList.remove('hidden');
                const countEl = document.getElementById('combinedMultiViewCount');
                if (countEl) countEl.textContent = combinedData.total_views || this.resultPhotos.length;

                const pill = document.getElementById('combinedMultiViewSeverityPill');
                const sev = (combinedData.combined_visual_severity || combinedData.highest_visual_severity || 'Low').toUpperCase();
                if (pill) {
                    const rvsiSuffix = combinedData.report_rvsi !== undefined && combinedData.report_rvsi !== null
                        ? ` (${Number(combinedData.report_rvsi).toFixed(1)})`
                        : '';
                    pill.textContent = `${sev}${rvsiSuffix}`;
                    pill.className = `severity-pill ${sev.toLowerCase()}`;
                }

                const listEl = document.getElementById('combinedMultiViewClassesList');
                if (listEl) {
                    const rows = Array.isArray(combinedData.class_assessments) && combinedData.class_assessments.length > 0
                        ? combinedData.class_assessments
                        : (combinedData.combined_classes || combinedData.detected_classes || []).map(cls => ({
                            defect_class: cls,
                            view_support: combinedData.per_class_view_support?.[cls] || `${this.resultPhotos.length}/${this.resultPhotos.length}`,
                            strongest_confidence_pct: combinedData.strongest_model_confidence?.[cls]
                                ? Math.round(combinedData.strongest_model_confidence[cls] * 100)
                                : null
                        }));
                    listEl.innerHTML = rows.map(item => {
                        const clsName = item.defect_class || item.class || 'Defect';
                        const support = item.view_support || `${combinedData.total_views || this.resultPhotos.length}/${combinedData.total_views || this.resultPhotos.length}`;
                        const confPct = item.strongest_confidence_pct !== undefined && item.strongest_confidence_pct !== null
                            ? `${Number(item.strongest_confidence_pct).toFixed(0)}%`
                            : (item.strongest_confidence ? `${Math.round(item.strongest_confidence * 100)}%` : '—');
                        return `
                            <div style="display: flex; align-items: center; justify-content: space-between; background: #1e293b; padding: 0.4rem 0.6rem; border-radius: 4px; font-size: 0.8rem;">
                                <span style="font-weight: 600; color: #f8fafc;">${clsName}</span>
                                <div style="display: flex; gap: 0.75rem; align-items: center; font-size: 0.74rem;">
                                    <span style="color: #94a3b8;">View Support: <strong style="color: #38bdf8;">${support}</strong></span>
                                    <span style="color: #94a3b8;">Peak Conf: <strong style="color: #10b981;">${confPct}</strong></span>
                                </div>
                            </div>
                        `;
                    }).join('');
                }
            } else {
                combinedCard.classList.add('hidden');
            }
        }

        // Integrity flag for unusual defect pairings
        const flagBanner = document.getElementById('unusualDefectBanner');
        const flagMsgEl = document.getElementById('unusualDefectMessage');
        if (flagBanner && flagMsgEl) {
            if (data.validation && data.validation.is_unusual) {
                flagBanner.classList.remove('hidden');
                flagMsgEl.textContent = data.validation.validation_message
                    || (data.validation.flag_reasons && data.validation.flag_reasons.length > 0 ? data.validation.flag_reasons.join(' • ') : '')
                    || 'Unusual defect-infrastructure pairing detected. Retained under canonical status Received for certified civil engineer review.';
            } else {
                flagBanner.classList.add('hidden');
            }
        }

        const noticeEl = document.getElementById('noticeText');
        if (noticeEl && ai.disclaimer) {
            noticeEl.textContent = ai.disclaimer;
        }

        // Select the first photo for canvas and detail rendering
        this.selectCitizenResultPhoto(0);
    },

    selectCitizenResultPhoto(index) {
        if (!this.resultPhotos || this.resultPhotos.length === 0) return;
        if (index < 0) index = 0;
        if (index >= this.resultPhotos.length) index = this.resultPhotos.length - 1;
        this.currentCitizenResultIdx = index;

        const total = this.resultPhotos.length;
        const counterEl = document.getElementById('citizenGalleryCounter');
        if (counterEl) {
            counterEl.textContent = `Photo ${index + 1} of ${total}`;
        }

        // Update pagination dots
        const dots = document.querySelectorAll('#citizenPaginationDots .citizen-dot');
        dots.forEach((dot, i) => {
            const isActive = i === index;
            dot.style.background = isActive ? '#38bdf8' : '#475569';
            dot.style.width = isActive ? '16px' : '6px';
        });

        const activeItem = this.resultPhotos[index];
        const ai = activeItem.assessment || {};
        const imgUrl = activeItem.image?.url;

        // Photo-specific defect telemetry
        const defectName = ai.defect_class || 'None Detected';
        const sev = ai.relative_severity || ai.severity || 'Low';
        const rvsiVal = ai.rvsi_score !== undefined && ai.rvsi_score !== null ? Number(ai.rvsi_score) : null;
        const sevEl = document.getElementById('resSeverity');
        if (sevEl) {
            sevEl.textContent = rvsiVal !== null
                ? `${sev.toUpperCase()} (RVSI: ${rvsiVal.toFixed(1)})`
                : `[ ${sev.toUpperCase()} ]`;
            sevEl.className = `severity-pill ${sev.toLowerCase()}`;
        }

        const classEl = document.getElementById('resDefectClass');
        if (classEl) classEl.textContent = defectName;

        const detections = (ai.detections && ai.detections.length > 0)
            ? ai.detections
            : (ai.defect_class && ai.defect_class !== 'None Detected' ? [ai] : []);
        const hasDetections = detections.length > 0;

        // Additional detected categories (display-only, preserving all accepted classes)
        const rawClasses = Array.isArray(ai.detected_classes) && ai.detected_classes.length > 0
            ? ai.detected_classes
            : detections.map(d => d.class_name || d.defect_class).filter(Boolean);
        const primaryLower = String(defectName || '').trim().toLowerCase();
        const seenExtra = new Set();
        const additionalClasses = [];
        rawClasses.forEach(c => {
            const label = String(c || '').trim();
            const key = label.toLowerCase();
            if (label && key !== 'none detected' && key !== primaryLower && !seenExtra.has(key)) {
                seenExtra.add(key);
                additionalClasses.push(label);
            }
        });
        const addRow = document.getElementById('resAdditionalClassesRow');
        const addEl = document.getElementById('resAdditionalClasses');
        if (addRow && addEl) {
            if (additionalClasses.length > 0) {
                addEl.textContent = additionalClasses.join(', ');
                addRow.classList.remove('hidden');
            } else {
                addEl.textContent = '—';
                addRow.classList.add('hidden');
            }
        }

        const confEl = document.getElementById('resConfidence');
        if (confEl) {
            confEl.textContent = hasDetections
                ? `${ai.confidence_percentage || Math.round((ai.confidence_score || 0) * 100)}%`
                : '—';
        }

        const areaEl = document.getElementById('resAreaRatio');
        if (areaEl) {
            areaEl.textContent = hasDetections
                ? `${ai.area_percentage || 0.0}% of image extent`
                : '0.0% of image extent';
        }

        // Compact collapsed-by-default expandable detection details (replaces stacked red severity pills)
        const badgeList = document.getElementById('multiDetectionsList');
        if (badgeList) {
            if (hasDetections) {
                const classCounts = {};
                const rowsHtml = detections.map(d => {
                    const cls = d.class_name || d.defect_class || 'Defect';
                    classCounts[cls] = (classCounts[cls] || 0) + 1;
                    const idxLabel = `${cls} #${classCounts[cls]}`;
                    const confVal = d.confidence !== undefined ? d.confidence : (d.confidence_score || 0);
                    const conf = Math.round(confVal * 100);
                    return `
                        <div class="detection-detail-row">
                            <span class="detection-detail-name">${idxLabel}</span>
                            <span class="detection-detail-conf">${conf}% confidence</span>
                        </div>
                    `;
                }).join('');
                badgeList.innerHTML = `
                    <details class="detection-details-accordion">
                        <summary class="detection-details-summary">
                            <span><i class='bx bx-list-ul'></i> View Detection Details (${detections.length} accepted)</span>
                            <i class='bx bx-chevron-down detection-details-chevron'></i>
                        </summary>
                        <div class="detection-details-list">${rowsHtml}</div>
                    </details>
                `;
            } else {
                badgeList.innerHTML = `<span class="badge-tag" style="background:#f1f5f9; color:#64748b;">No defect detections above threshold in this photo</span>`;
            }
        }

        if (imgUrl) {
            this.drawBoundingBoxOnCanvas(imgUrl, ai);
        }
    },

    renderBatchCompletion(data) {
        const batchCard = document.getElementById('batchCompletionCard');
        const combinedCard = document.getElementById('combinedMultiViewCard');
        if (combinedCard) combinedCard.classList.add('hidden');

        if (!batchCard) return;

        batchCard.classList.remove('hidden');

        const reports = data.reports || [];
        const heading = document.getElementById('batchCompletionHeading');
        if (heading) {
            heading.textContent = `${reports.length} Infrastructure Observations Submitted Successfully`;
        }

        const list = document.getElementById('batchObservationsList');
        if (list) {
            list.innerHTML = reports.map((r, idx) => {
                const rep = r.report || {};
                const meta = rep.metadata || {};
                const ai = r.ai_assessment || r.assessment || {};
                const repId = r.display_id || rep.display_id || meta.display_id || (r.report_id ? `#REP-${String(r.report_id).slice(-6).toUpperCase()}` : `#OBS-${idx + 1}`);
                const cls = ai.defect_class || r.defect_class || meta.defect_class || 'None Detected';
                const sevRaw = ai.relative_severity || r.relative_severity || meta.relative_severity || 'Low';
                const sev = String(sevRaw).toUpperCase();
                const loc = r.location || rep.location_name || meta.location_name || 'Corridor';
                const confNum = (ai.confidence_score !== undefined && ai.confidence_score !== null)
                    ? Number(ai.confidence_score)
                    : (r.confidence !== undefined && r.confidence !== null ? Number(r.confidence) : 0);
                const conf = (cls !== 'None Detected' && confNum > 0) ? `${Math.round(confNum * 100)}%` : '—';
                const rvsiVal = (ai.rvsi_score !== undefined && ai.rvsi_score !== null)
                    ? Number(ai.rvsi_score)
                    : (meta.report_rvsi !== undefined && meta.report_rvsi !== null ? Number(meta.report_rvsi) : null);
                const rvsiBadge = rvsiVal !== null ? ` • RVSI ${rvsiVal.toFixed(1)}` : '';
                return `
                    <div style="background: #1e293b; border: 1px solid #334155; border-radius: 6px; padding: 0.6rem 0.8rem; display: flex; justify-content: space-between; align-items: center; gap: 0.5rem;">
                        <div>
                            <div style="font-size: 0.85rem; font-weight: 700; color: #38bdf8;">${repId} — ${cls} (${conf}${rvsiBadge})</div>
                            <div style="font-size: 0.75rem; color: #94a3b8;"><i class='bx bx-map-pin'></i> ${loc}</div>
                        </div>
                        <span class="severity-pill ${sev.toLowerCase()}" style="font-size: 0.7rem; padding: 2px 8px;">${sev}</span>
                    </div>
                `;
            }).join('');
        }

        // Scroll to batch completion card
        batchCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    },

    drawBoundingBoxOnCanvas(imageUrl, aiData) {
        const canvas = document.getElementById('detectionCanvas');
        const placeholder = document.getElementById('canvasPlaceholder');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');

        const resolvedUrl = window.Api?.resolveImageUrl(imageUrl) || imageUrl;

        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
            if (placeholder) placeholder.classList.add('hidden');

            const origW = img.naturalWidth || img.width;
            const origH = img.naturalHeight || img.height;
            canvas.width = origW;
            canvas.height = origH;
            ctx.drawImage(img, 0, 0, origW, origH);

            const detections = (aiData.detections && aiData.detections.length > 0)
                ? aiData.detections
                : (aiData.defect_class && aiData.defect_class !== 'None Detected' ? [aiData] : []);

            if (detections.length === 0) {
                // Zero detections overlay banner
                const bannerH = Math.max(40, Math.round(origH * 0.08));
                ctx.fillStyle = 'rgba(15, 23, 42, 0.85)';
                ctx.fillRect(0, 0, origW, bannerH);
                ctx.fillStyle = '#10b981';
                const fontSize = Math.max(14, Math.round(origW * 0.024));
                ctx.font = `600 ${fontSize}px "Inter", sans-serif`;
                ctx.fillText('No Structural Defects Detected (Confidence >= 30%)', 16, Math.round(bannerH * 0.65));
                return;
            }

            // Render responsive bounding boxes for each detection
            detections.forEach(det => {
                let xmin, ymin, xmax, ymax;

                if (det.bounding_box && typeof det.bounding_box === 'object' && !Array.isArray(det.bounding_box)) {
                    xmin = det.bounding_box.xmin;
                    ymin = det.bounding_box.ymin;
                    xmax = det.bounding_box.xmax;
                    ymax = det.bounding_box.ymax;
                } else if (Array.isArray(det.bounding_box)) {
                    ymin = det.bounding_box[0] * origH;
                    xmin = det.bounding_box[1] * origW;
                    ymax = det.bounding_box[2] * origH;
                    xmax = det.bounding_box[3] * origW;
                } else if (Array.isArray(det.normalized_box)) {
                    ymin = det.normalized_box[0] * origH;
                    xmin = det.normalized_box[1] * origW;
                    ymax = det.normalized_box[2] * origH;
                    xmax = det.normalized_box[3] * origW;
                } else {
                    return;
                }

                xmin = Math.max(0, Math.min(origW, xmin));
                ymin = Math.max(0, Math.min(origH, ymin));
                xmax = Math.max(xmin, Math.min(origW, xmax));
                ymax = Math.max(ymin, Math.min(origH, ymax));

                const boxW = xmax - xmin;
                const boxH = ymax - ymin;

                const defectClass = det.class_name || det.defect_class || 'Defect';
                const color = defectClass === 'Pothole' ? '#ef4444' : (defectClass === 'Crack' ? '#f59e0b' : '#06b6d4');

                // Responsive stroke width
                const lineWidth = Math.max(3, Math.round(origW / 240));
                ctx.strokeStyle = color;
                ctx.lineWidth = lineWidth;
                ctx.setLineDash([lineWidth * 2, lineWidth]);
                ctx.strokeRect(xmin, ymin, boxW, boxH);
                ctx.setLineDash([]);

                // Label background pill with smart edge-clamping and collision handling
                const confVal = det.confidence !== undefined ? det.confidence : (det.confidence_score || 0.0);
                const confText = Math.round(confVal * 100);
                const sevVal = det.severity || det.relative_severity || '';
                const labelText = sevVal
                    ? `[ ${defectClass} • ${confText}% • ${sevVal} ]`
                    : `[ ${defectClass} • ${confText}% ]`;

                const fontSize = Math.max(13, Math.round(origW * 0.022));
                ctx.font = `bold ${fontSize}px "JetBrains Mono", monospace`;
                const textWidth = ctx.measureText(labelText).width;
                const pillW = textWidth + 16;
                const pillH = fontSize + 12;

                // Clamp horizontally within image bounds
                const pillX = Math.max(2, Math.min(origW - pillW - 2, xmin));

                // Position label above box if space permits, else inside top edge of box
                let pillY = (ymin >= pillH + 4) ? (ymin - pillH - 2) : (ymin + lineWidth + 2);

                // Anti-collision offset for multiple overlapping labels
                if (!window._drawnPills) window._drawnPills = [];
                for (const prev of window._drawnPills) {
                    if (Math.abs(prev.x - pillX) < pillW * 0.7 && Math.abs(prev.y - pillY) < pillH) {
                        pillY = prev.y + pillH + 4;
                    }
                }
                window._drawnPills.push({ x: pillX, y: pillY, w: pillW, h: pillH });

                ctx.fillStyle = 'rgba(15, 23, 42, 0.92)';
                ctx.fillRect(pillX, pillY, pillW, pillH);
                ctx.strokeStyle = color;
                ctx.lineWidth = 1;
                ctx.strokeRect(pillX, pillY, pillW, pillH);

                ctx.fillStyle = color;
                ctx.fillText(labelText, pillX + 8, pillY + fontSize + 2);
            });
            window._drawnPills = [];
        };

        img.onerror = () => {
            if (placeholder) placeholder.classList.add('hidden');
            const placeholderW = 640;
            const placeholderH = 400;
            canvas.width = placeholderW;
            canvas.height = placeholderH;
            ctx.fillStyle = '#0f172a';
            ctx.fillRect(0, 0, placeholderW, placeholderH);
            ctx.fillStyle = '#f59e0b';
            ctx.font = 'bold 15px "Inter", sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText('Evidence image unavailable', 320, 185);
            ctx.fillStyle = '#94a3b8';
            ctx.font = '12px "Inter", sans-serif';
            ctx.fillText('Source photographic file could not be loaded.', 320, 215);
        };

        img.src = resolvedUrl;
    }
};

window.Submission = Submission;
