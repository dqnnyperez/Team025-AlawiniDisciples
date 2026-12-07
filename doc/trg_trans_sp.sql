-- ------------------------------------------------------------
-- TRIGGER 
-- Used in deletion functionality (step 2)
-- ------------------------------------------------------------
-- Event: BEFORE DELETE on Camera

-- Condition: IF NOT EXISTS (guards against double-archiving)

-- Action: archives the camera row into Deleted_Camera and its
--         Agency_Camera links into Deleted_Camera_Agency
-- ------------------------------------------------------------

DELIMITER $$

CREATE TRIGGER trg_camera_soft_delete
BEFORE DELETE ON Camera
FOR EACH ROW
BEGIN
    DECLARE del_reason TEXT;

    IF NOT EXISTS (SELECT 1 FROM Deleted_Camera WHERE cameraID = OLD.cameraID) THEN
        SELECT reason INTO del_reason
        FROM Deletion_Request
        WHERE cameraID = OLD.cameraID AND status = 'pending'
        LIMIT 1;

        INSERT INTO Deleted_Camera (
            cameraID, latitude, longitude, direction,
            surv_type, surv_zone, camera_type,
            deletion_reason, status, deleted_at
        )
        VALUES (
            OLD.cameraID, OLD.latitude, OLD.longitude, OLD.direction,
            OLD.surv_type, OLD.surv_zone, OLD.camera_type,
            del_reason, 'pending', NOW()
        );

        -- archive Agency_Camera links BEFORE the cascade removes them
        INSERT INTO Deleted_Camera_Agency (cameraID, agencyID, deleted_at)
        SELECT cameraID, agencyID, NOW()
        FROM Agency_Camera
        WHERE cameraID = OLD.cameraID;

    END IF;
END$$

DELIMITER ;



-- ------------------------------------------------------------
-- TRANSACTION: file + process a deletion request
-- Used in deletion functionality (step 2)
-- ------------------------------------------------------------
-- Isolation level: SERIALIZABLE, to prevent two concurrent
-- deletion requests processing the same camera (phantom reads
-- that could let two users both believe a request is safe to file)
-- ------------------------------------------------------------

DELIMITER $$

CREATE PROCEDURE ProcessCameraDeletion (
    IN p_cameraID BIGINT,
    IN p_reason   TEXT
)
BEGIN
    DECLARE camera_exists                INT DEFAULT 0;
    DECLARE agencies_losing_last_camera  TEXT DEFAULT NULL;
    DECLARE previous_rejected_at         DATETIME DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
    START TRANSACTION;

    -- Guard: reason is required
    IF p_reason IS NULL OR TRIM(p_reason) = '' THEN
        ROLLBACK;
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'A deletion reason is required.';
    END IF;

    -- Guard: a camera can only be deleted while it exists
    SELECT COUNT(*) INTO camera_exists
    FROM Camera
    WHERE cameraID = p_cameraID;

    IF camera_exists = 0 THEN
        ROLLBACK;
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'This camera does not exist.';
    ELSE
        -- ------------------------------------------------------------
        -- ADVANCED QUERY 1: agencies for which this camera is the
        -- last tracked camera. Also run pre delete 
        SELECT GROUP_CONCAT(a.name SEPARATOR ', ') INTO agencies_losing_last_camera
        FROM Agency a
        JOIN Agency_Camera ac ON a.agencyID = ac.agencyID AND ac.cameraID = p_cameraID
        LEFT JOIN Agency_Camera ac2
            ON ac2.agencyID = a.agencyID AND ac2.cameraID != p_cameraID
        GROUP BY a.agencyID, a.name
        HAVING COUNT(ac2.cameraID) = 0;
        -- ------------------------------------------------------------
        -- ADVANCED QUERY 2: flag (informational only, non-blocking)
        -- whether a prior deletion request for this same camera was
        -- rejected, and when
        SELECT dr.completed_at INTO previous_rejected_at
        FROM Deletion_Request dr
        JOIN (
            SELECT cameraID, MAX(completed_at) AS max_completed_at
            FROM Deletion_Request
            WHERE status = 'rejected'
            GROUP BY cameraID
        ) latest
            ON latest.cameraID = dr.cameraID
            AND latest.max_completed_at = dr.completed_at
        WHERE dr.cameraID = p_cameraID
          AND dr.status = 'rejected'
        LIMIT 1;
        -- ------------------------------------------------------------

        -- log request as pending
        INSERT INTO Deletion_Request (cameraID, reason, status, requested_at)
        VALUES (p_cameraID, p_reason, 'pending', NOW());

        -- triggers trg_camera_soft_delete, which archives the camera
        -- and its agency links before delete + cascade
        DELETE FROM Camera WHERE cameraID = p_cameraID;

        COMMIT;

        SELECT p_cameraID                      AS camera_id,
               agencies_losing_last_camera      AS agencies_now_with_zero_cameras,
               previous_rejected_at             AS previously_rejected_at;
    END IF;
END$$

DELIMITER ;

-- ------------------------------------------------------------
-- COMPANION STORED PROCEDURE: admin review of pending requests
-- NOT the transaction to be graded, but just an extra transaction,
-- as it does not fulfill the advanced queries requirement. 
-- The transaction to be graded, with the advanced queries, is above. 
-- 
-- Used in deletion functionality (step 2)
-- ------------------------------------------------------------
-- 'accepted': deletion stands, finalizes both status fields to 'accepted'
-- 'rejected': restores the camera and agency links, removes the archive
--             rows, marks the request 'rejected' (kept for audit)
-- ------------------------------------------------------------

DELIMITER $$

CREATE PROCEDURE ReviewDeletionRequest (
    IN p_deletionID INT,
    IN p_decision   VARCHAR(10)  
)
BEGIN
    DECLARE v_cameraID BIGINT DEFAULT NULL;
    DECLARE v_status   VARCHAR(20) DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
    START TRANSACTION;

    SELECT cameraID, status INTO v_cameraID, v_status
    FROM Deletion_Request
    WHERE deletionID = p_deletionID
    FOR UPDATE;

    IF v_cameraID IS NULL THEN
        ROLLBACK;
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'No such deletion request.';

    ELSEIF v_status != 'pending' THEN
        ROLLBACK;
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'This request has already been reviewed.';

    ELSEIF p_decision = 'rejected' THEN
        -- restore the camera
        INSERT INTO Camera (cameraID, latitude, longitude, direction,
                             surv_type, surv_zone, camera_type)
        SELECT cameraID, latitude, longitude, direction,
               surv_type, surv_zone, camera_type
        FROM Deleted_Camera
        WHERE cameraID = v_cameraID;

        -- restore its agency links
        INSERT INTO Agency_Camera (cameraID, agencyID)
        SELECT cameraID, agencyID
        FROM Deleted_Camera_Agency
        WHERE cameraID = v_cameraID;

        -- clear the archive now that the camera is live again
        DELETE FROM Deleted_Camera_Agency WHERE cameraID = v_cameraID;
        DELETE FROM Deleted_Camera WHERE cameraID = v_cameraID;

        UPDATE Deletion_Request
        SET status = 'rejected', completed_at = NOW()
        WHERE deletionID = p_deletionID;

        COMMIT;
        SELECT p_deletionID AS deletion_id,
               'rejected'   AS new_status,
               v_cameraID   AS restored_camera;

    ELSEIF p_decision = 'accepted' THEN
        UPDATE Deletion_Request
        SET status = 'accepted', completed_at = NOW()
        WHERE deletionID = p_deletionID;

        UPDATE Deleted_Camera
        SET status = 'accepted'
        WHERE cameraID = v_cameraID;

        COMMIT;
        SELECT p_deletionID AS deletion_id,
               'accepted'   AS new_status,
               v_cameraID   AS confirmed_camera;

    ELSE
        ROLLBACK;
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'p_decision must be ''accepted'' or ''rejected''.';
    END IF;
END$$

DELIMITER ;

-- Transparency Report --:

DELIMITER //

DROP PROCEDURE IF EXISTS GenerateTransparencyReport //

CREATE PROCEDURE GenerateTransparencyReport(
    IN inputAgencyID VARCHAR(255),
    IN startDate DATE,
    IN endDate DATE,
    IN reason VARCHAR(255)
)
BEGIN
    DECLARE agencyExists INT DEFAULT 0;
    DECLARE agencyName VARCHAR(255);
    DECLARE totalSearches INT DEFAULT 0;

    IF startDate IS NULL
       OR endDate IS NULL
       OR startDate > endDate THEN 
       SELECT 'ERROR: INVALID DATES' AS errorMessage;
    ELSE
        SELECT COUNT(*), MAX(name)
        INTO agencyExists, agencyName
        FROM Agency
        WHERE agencyID = inputAgencyID;
        IF agencyExists = 0 THEN
            SELECT 'ERROR: AGENCY DOES NOT EXIST' AS errorMessage;
        ELSE
            SELECT COUNT(sr.searchID)
            INTO totalSearches
            FROM Search_Request sr
            JOIN Officer o ON sr.officerID = o.officerID
            WHERE o.agencyID = inputAgencyID
              AND sr.searchtime >= startDate
              AND sr.searchtime < DATE_ADD(endDate, INTERVAL 1 DAY)
              AND (reason IS NULL
                    OR reason = ''
                    OR sr.reason LIKE reason
                  );

            IF totalSearches = 0 THEN
                SELECT 'NO SEARCH RESULTS' AS errorMessage;
            ELSE
                SELECT agencyName AS agencyName,
                       startDate AS reportStart,
                       endDate AS reportEnd,
                       reason AS reasonFilter,
                       totalSearches AS totalSearches;
                -- ADVANCED QUERY 1 -- :
                SELECT sr.reason AS searchReason, COUNT(sr.searchID) AS searchCount, COUNT(DISTINCT sr.officerID) AS officerCount, 100.0 * COUNT(sr.searchID) / totalSearches AS percentOfSearches
                FROM Search_Request sr
                JOIN Officer o ON sr.officerID = o.officerID
                JOIN Agency a ON o.agencyID = a.agencyID
                WHERE a.agencyID = inputAgencyID
                  AND sr.searchtime >= startDate
                  AND sr.searchtime < DATE_ADD(endDate, INTERVAL 1 DAY)
                  AND (reason IS NULL
                        OR reason = ''
                        OR sr.reason LIKE reason)
                GROUP BY sr.reason
                ORDER BY searchCount DESC
                LIMIT 15;
                -- ADVANCED QUERY 2 -- :
                SELECT DATE(sr.searchtime) AS searchDate, COUNT(sr.searchID) AS searchCount, COUNT(DISTINCT sr.officerID) AS activeOfficerCount, COUNT(DISTINCT sr.caseID) AS distinctCaseCount
                FROM Search_Request sr
                JOIN Officer o ON sr.officerID = o.officerID
                JOIN Agency a ON o.agencyID = a.agencyID
                WHERE a.agencyID = inputAgencyID
                  AND sr.searchtime >= startDate
                  AND sr.searchtime < DATE_ADD(endDate, INTERVAL 1 DAY)
                  AND (reason IS NULL
                        OR reason = ''
                        OR sr.reason LIKE reason)
                GROUP BY DATE(sr.searchtime)
                ORDER BY searchDate;
            END IF;
        END IF;
    END IF;
END //

DELIMITER ;

