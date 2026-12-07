-- ============================================================
-- DELETION FUNCTIONALITY: STEP 1 
-- New tables for camera community deletions feature 
-- + demo data for end-to-end testing 


-- Feature Reqs: DELETE (CRUD), Trigger, Transaction, Constraint
-- ============================================================

-- get rid of tables already in SQL, reload them in 
-- DROP TABLE IF EXISTS Deleted_Camera_Agency;
-- DROP TABLE IF EXISTS Deleted_Camera;
-- DROP TABLE IF EXISTS Deletion_Request;
 
-- ------------------------------------------------------------
-- Deletion_Request
-- Logs every deletion request a user files. cameraID is a
-- plain BIGINT, not a FK to Camera (which has been deleted)
-- ------------------------------------------------------------
CREATE TABLE Deletion_Request (
    deletionID    INT AUTO_INCREMENT PRIMARY KEY,
    cameraID      BIGINT NOT NULL,
    reason        TEXT NOT NULL,              -- constraint: reason can never be null
    status        ENUM('pending', 'accepted', 'rejected')
                  NOT NULL DEFAULT 'pending',
    requested_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at  DATETIME NULL
);
 
-- ------------------------------------------------------------
-- Deleted_Camera
-- Archive of the camera's data when it was removed
-- from the live Camera table. Populated only by the
-- trg_camera_soft_delete trigger. If camera rejected, 
-- it automatically goes back to Camera
-- ------------------------------------------------------------
CREATE TABLE Deleted_Camera (
    cameraID         BIGINT PRIMARY KEY,
    latitude         DEC(10,7),
    longitude        DEC(10,7),
    direction        INT,
    surv_type        VARCHAR(255),
    surv_zone        VARCHAR(255),
    camera_type      VARCHAR(255),
    deletion_reason  TEXT,
    status           ENUM('pending', 'accepted') NOT NULL DEFAULT 'pending', 
    deleted_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
 
-- ------------------------------------------------------------
-- Deleted_Camera_Agency
-- Archive of the camera's Agency_Camera links, captured before
-- Agency_Camera's ON DELETE CASCADE 
-- ------------------------------------------------------------
CREATE TABLE Deleted_Camera_Agency (
    cameraID    BIGINT,
    agencyID    VARCHAR(255),
    deleted_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (cameraID, agencyID)
);
 
-- ------------------------------------------------------------
-- Demo data: dummy cameras, safely namespaced above 90000000000
-- to prevent any collision w actual data 
-- ------------------------------------------------------------

-- INSERT INTO Camera (cameraID, latitude, longitude, direction, surv_type, surv_zone, camera_type)
-- VALUES
--    (90000000001, 40.1092000, -88.2272000, 0,   'public', 'bank', 'dome'),
--    (90000000002, 40.1101000, -88.2280000, 90,  'public', 'bank', 'dome'),
--    (90000000003, 40.1075000, -88.2251000, 180, 'public', 'traffic', 'fixed'),
--    (90000000004, 40.1120000, -88.2298000, 270, 'public', 'bank', 'dome'),
--    (90000000005, 40.1063000, -88.2233000, 45,  'public', 'traffic', 'fixed');

-- link dummy cameras to agencyID: Q10000 (Lake Forest PD) so JOIN 
-- in ProcessCameraDeletion is testable (i.e., returns data). 

-- INSERT INTO Agency_Camera (cameraID, agencyID)
-- VALUES
--    (90000000001, 'Q10000'),
--    (90000000002, 'Q10000'),
--    (90000000003, 'Q10000'),   
--    (90000000004, 'Q10001'),   -- Q10001: only 1 camera for "last camera" flag
