from flask import Flask, render_template, request
import mysql.connector
from mysql.connector import Error
import config

from flask import session
from functools import wraps
from flask import session, redirect, url_for


import json
 

app = Flask(__name__)

app.secret_key = config.SECRET_KEY

def get_db_connection():
    """Return a new MySQL connection using values from config.py."""
    return mysql.connector.connect(
        host=config.DB_HOST,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=config.DB_NAME,
        port=config.DB_PORT,
    )


def admin_required(view_func):
    """Redirect to /admin/login unless the session is flagged as admin."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)
    return wrapped


# ============================= ROUTES ============================= #
@app.route("/", methods=["GET"])
def index():
    plate = request.args.get("q", "").strip()
    results = []
    error = None

    if plate:
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            query = (
                "SELECT sr.plate, sr.officerID, o.officerName, "
                "sr.searchtime, sr.reason "
                "FROM Search_Request sr "
                "JOIN Officer o ON o.officerID = sr.officerID "
                "WHERE sr.plate LIKE %s "
                "ORDER BY sr.searchtime DESC "
                "LIMIT 50"
            )
            cursor.execute(query, (f"%{plate}%",))
            results = cursor.fetchall()
        except Error as e:
            error = str(e)
        finally:
            try:
                cursor.close()
                conn.close()
            except Exception:
                pass

    return render_template(
        "index.html",
        results=results,
        error=error,
        q=plate,
        maps_api_key=config.GOOGLE_MAPS_API_KEY,
    )

# ----------- MAP FUNCTIONALITIES ----------- #
@app.route("/map-data", methods=["GET"])
def camera_map_data():
    """Returns all cameras with lat/lng as JSON, for the map's JS to fetch."""
    cameras = []
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT cameraID, latitude, longitude, direction, surv_type, "
            "surv_zone, camera_type "
            "FROM Camera "
            "WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
        )
        cameras = cursor.fetchall()
    except Error:
        cameras = []
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
    return json.dumps(cameras, default=str), 200, {"Content-Type": "application/json"}


 
# =================== TRANSPARENCY REPORT =================== #

@app.route("/transparency-report", methods=["GET"])
def transparency_report():
    return render_template("transparency_report.html")

@app.route("/transparency", methods=["GET"])
def transparency():
    agency = request.args.get("agency", "").strip()
    start  = request.args.get("start", "").strip()
    end    = request.args.get("end", "").strip()
    reason = request.args.get("reason", "").strip()

    agencies = []
    summary, reason_dist, daily = {}, [], []
    message = None   # message returned BY the procedure (bad dates / no agency / no rows)
    error = None     # connection or SQL error
    ran = False

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Populate the agency dropdown (agency is required by the procedure)
        cursor.execute("SELECT agencyID, name FROM Agency ORDER BY name")
        agencies = cursor.fetchall()

        # Only call the procedure once the user has picked an agency + both dates
        if agency and start and end:
            ran = True
            cursor.callproc(
                "GenerateTransparencyReport",
                [agency, start, end, reason if reason else None],
            )
            sets = [r.fetchall() for r in cursor.stored_results()]

            # Procedure returns EITHER one {errorMessage} set OR three data sets
            if len(sets) == 1 and sets[0] and "errorMessage" in sets[0][0]:
                message = sets[0][0]["errorMessage"]
            elif sets:
                summary     = sets[0][0] if sets[0] else {}
                reason_dist = sets[1] if len(sets) > 1 else []
                daily       = sets[2] if len(sets) > 2 else []
    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template(
        "transparency.html",
        agencies=agencies, summary=summary, reason_dist=reason_dist,
        daily=daily, message=message, error=error, ran=ran,
        agency=agency, start=start, end=end, reason=reason,
    )

@app.route("/leaderboard", methods=["GET"])
def leaderboard():
    """Advanced query: officers whose search count is above their agency's average."""
    results = []
    error = None

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        query = (
            "SELECT o.officerID, o.officerName, a.name AS agencyName, "
            "       COUNT(sr.searchID) AS officerSearchCount "
            "FROM Agency a "
            "JOIN Officer o ON o.agencyID = a.agencyID "
            "JOIN Search_Request sr ON sr.officerID = o.officerID "
            "JOIN ( "
            "    SELECT o2.agencyID, "
            "           COUNT(sr2.searchID) / COUNT(DISTINCT sr2.officerID) AS avgSearches "
            "    FROM Search_Request sr2 "
            "    JOIN Officer o2 ON o2.officerID = sr2.officerID "
            "    GROUP BY o2.agencyID "
            ") AS agencyAverages ON agencyAverages.agencyID = o.agencyID "
            "GROUP BY o.officerID, o.officerName, a.name, o.agencyID, agencyAverages.avgSearches "
            "HAVING COUNT(sr.searchID) > agencyAverages.avgSearches "
            "ORDER BY officerSearchCount DESC "
            "LIMIT 15"
        )
        cursor.execute(query)
        results = cursor.fetchall()
    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template("leaderboard.html", results=results, error=error)

@app.route("/flock-portal-stats", methods=["GET"])
def flock_portal_stats():
    results = []
    error = None

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        query = (
            "SELECT a.has_flock_portal, "
            "       COUNT(DISTINCT a.agencyID) AS number_of_agencies, "
            "       ROUND(AVG(agency_metrics.searches_per_agency), 2) AS avg_searches_per_agency, "
            "       ROUND(AVG(agency_metrics.officers_per_agency), 2) AS avg_officers_per_agency, "
            "       ROUND(AVG(agency_metrics.avg_netws_per_search), 2) AS avg_networks_searched, "
            "       ROUND(AVG(agency_metrics.avg_devcs_per_search), 2) AS avg_devices_searched "
            "FROM Agency a "
            "JOIN (SELECT a2.agencyID, "
            "             COUNT(sr.searchID) AS searches_per_agency, "
            "             COUNT(DISTINCT o2.officerID) AS officers_per_agency, "
            "             AVG(sr.networks_searched_total) AS avg_netws_per_search, "
            "             AVG(sr.devices_searched_total) AS avg_devcs_per_search "
            "      FROM Agency a2 "
            "      JOIN Officer o2 ON a2.agencyID = o2.agencyID "
            "      JOIN Search_Request sr ON o2.officerID = sr.officerID "
            "      GROUP BY a2.agencyID) AS agency_metrics "
            "ON a.agencyID = agency_metrics.agencyID "
            "GROUP BY a.has_flock_portal "
            "LIMIT 15"
        )
        cursor.execute(query)
        results = cursor.fetchall()
    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template("flock_portal_stats.html", results=results, error=error)

@app.route("/repeat-searches", methods=["GET"])
def repeat_searches():
    results = []
    error = None

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        query = (
            "SELECT sr.officerID, o.officerName, sr.plate, "
            "       DATE(sr.searchtime) AS search_date, "
            "       COUNT(*) AS same_day_searches "
            "FROM Search_Request sr "
            "JOIN Officer o ON sr.officerID = o.officerID "
            "WHERE sr.plate IS NOT NULL "
            "GROUP BY sr.officerID, o.officerName, sr.plate, DATE(sr.searchtime) "
            "HAVING COUNT(*) > 1 "
            "ORDER BY (search_date IS NULL), same_day_searches DESC "
            "LIMIT 15"
        )
        cursor.execute(query)
        results = cursor.fetchall()
    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template("repeat_searches.html", results=results, error=error)



# =================== SEARCH FUNCTIONALITY =================== #
@app.route("/search", methods=["GET"])
def search():
    plate = request.args.get("plate", "").strip()
    surv_type = request.args.get("surv_type", "").strip()
    surv_zone = request.args.get("surv_zone", "").strip()
    officer_name = request.args.get("officer_name", "").strip()

    results = []
    error = None
    surv_types = []
    surv_zones = []
    searched = False

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Populate dropdown options
        cursor.execute(
            "SELECT DISTINCT surv_type FROM Camera WHERE surv_type IS NOT NULL ORDER BY surv_type"
        )
        surv_types = [row["surv_type"] for row in cursor.fetchall()]

        cursor.execute(
            "SELECT DISTINCT surv_zone FROM Camera WHERE surv_zone IS NOT NULL ORDER BY surv_zone"
        )
        surv_zones = [row["surv_zone"] for row in cursor.fetchall()]

        conditions = []
        params = []

        if plate:
            conditions.append("sr.plate LIKE %s")
            params.append(f"%{plate}%")
        if officer_name:
            conditions.append("o.officerName LIKE %s")
            params.append(f"%{officer_name}%")
        if surv_type:
            conditions.append("c.surv_type = %s")
            params.append(surv_type)
        if surv_zone:
            conditions.append("c.surv_zone = %s")
            params.append(surv_zone)

        if conditions:
            searched = True
            where_clause = " AND ".join(conditions)
            query = (
                "SELECT DISTINCT sr.searchID, sr.plate, sr.officerID, o.officerName, "
                "sr.searchtime, sr.reason, sr.caseID "
                "FROM Search_Request sr "
                "JOIN Officer o ON o.officerID = sr.officerID "
                "LEFT JOIN Agency_Camera ac ON ac.agencyID = o.agencyID "
                "LEFT JOIN Camera c ON c.cameraID = ac.cameraID "
                f"WHERE {where_clause} "
                "ORDER BY sr.searchtime DESC "
                "LIMIT 50"
            )
            cursor.execute(query, tuple(params))
            results = cursor.fetchall()

    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template(
        "search.html",
        results=results,
        error=error,
        searched=searched,
        plate=plate,
        officer_name=officer_name,
        surv_type=surv_type,
        surv_zone=surv_zone,
        surv_types=surv_types,
        surv_zones=surv_zones,
    )



# =================== CRUD FUNCTIONALITY =================== #

@app.route("/camera-update", methods=["GET", "POST"])
def camera_update():
    error = None
    message = None
    camera_id = ""       # only used for the update form now
    latitude = ""
    longitude = ""
    direction = ""
    camera_type = ""
    surv_type = ""
    surv_zone = ""
    agency_id = ""
    cameras = []
    surv_types = []
    surv_zones = []
    agencies = []

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT cameraID, surv_type, surv_zone FROM Camera ORDER BY cameraID DESC LIMIT 15"
        )
        cameras = cursor.fetchall()
        cursor.execute(
            "SELECT DISTINCT surv_type FROM Camera WHERE surv_type IS NOT NULL ORDER BY surv_type"
        )
        surv_types = [row["surv_type"] for row in cursor.fetchall()]
        cursor.execute(
            "SELECT DISTINCT surv_zone FROM Camera WHERE surv_zone IS NOT NULL ORDER BY surv_zone"
        )
        surv_zones = [row["surv_zone"] for row in cursor.fetchall()]
        cursor.execute("SELECT agencyID, name FROM Agency ORDER BY name")
        agencies = cursor.fetchall()

        if request.method == "POST":
            action = request.form.get("action", "update").strip().lower()
            surv_type = request.form.get("surv_type", "").strip()
            surv_zone = request.form.get("surv_zone", "").strip()
            agency_id = request.form.get("agency_id", "").strip()

            if action == "submit":
                latitude = request.form.get("latitude", "").strip()
                longitude = request.form.get("longitude", "").strip()
                direction = request.form.get("direction", "").strip()
                camera_type = request.form.get("camera_type", "").strip()

                if not latitude or not longitude:
                    error = "Latitude and longitude are both required."
                elif not surv_type and not surv_zone:
                    error = "Enter a surveillance type or surveillance zone."
                elif camera_type not in ("dome", "fixed", ""):
                    error = "Camera type must be 'dome' or 'fixed'."
                else:
                    try:
                        lat_val = float(latitude)
                        lng_val = float(longitude)
                    except ValueError:
                        lat_val = None
                        error = "Latitude and longitude must be numeric."

                    if not error:
                        # Auto-generate the next cameraID rather than
                        # requiring user to supply one
                        conn.commit()
                        conn.start_transaction()
                        cursor.execute("SELECT COALESCE(MAX(cameraID), 0) + 1 AS next_id FROM Camera FOR UPDATE")
                        new_camera_id = cursor.fetchone()["next_id"]

                        cursor.execute(
                            "INSERT INTO Camera (cameraID, latitude, longitude, direction, "
                            "camera_type, surv_type, surv_zone) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (
                                new_camera_id,
                                lat_val,
                                lng_val,
                                direction or None,
                                camera_type or None,
                                surv_type or None,
                                surv_zone or None,
                            ),
                        )

                        # Agency is optional -- Agency_Camera has no FK
                        # back from Camera, so a camera can exist with no
                        # agency link. Only insert a link if one was chosen.
                        if agency_id:
                            cursor.execute(
                                "INSERT INTO Agency_Camera (cameraID, agencyID) VALUES (%s, %s)",
                                (new_camera_id, agency_id),
                            )

                        conn.commit()
                        message = f"Camera {new_camera_id} submitted successfully."
                        latitude = longitude = direction = camera_type = agency_id = ""

            elif action == "update":
                camera_id = request.form.get("camera_id", "").strip()
                direction = request.form.get("direction", "").strip()

                if not camera_id:
                    error = "Camera ID is required."
                elif not camera_id.isdigit():
                    error = "Camera ID must be numeric."
                else:
                    cursor.execute(
                        "SELECT cameraID, surv_type, surv_zone, direction FROM Camera WHERE cameraID = %s",
                        (camera_id,),
                    )
                    existing = cursor.fetchone()
                    if not existing:
                        error = f"No camera found with ID {camera_id}."
                    else:
                        new_surv_type = surv_type or existing["surv_type"]
                        new_surv_zone = surv_zone or existing["surv_zone"]
                        new_direction = direction or existing["direction"]
                        cursor.execute(
                            "UPDATE Camera SET surv_type = %s, surv_zone = %s, direction = %s WHERE cameraID = %s",
                            (new_surv_type, new_surv_zone, new_direction, camera_id),
                        )

                        # Agency is optional here too 
                        if agency_id:
                            cursor.execute(
                                "SELECT 1 FROM Agency_Camera WHERE cameraID = %s AND agencyID = %s",
                                (camera_id, agency_id),
                            )
                            if not cursor.fetchone():
                                cursor.execute(
                                    "INSERT INTO Agency_Camera (cameraID, agencyID) VALUES (%s, %s)",
                                    (camera_id, agency_id),
                                )

                        conn.commit()
                        message = f"Camera {camera_id} updated successfully."
            else:
                error = "Choose a valid form action."

            if message and not error:
                cursor.execute(
                    "SELECT cameraID, surv_type, surv_zone FROM Camera ORDER BY cameraID DESC LIMIT 15"
                )
                cameras = cursor.fetchall()

    except Error as e:
        error = str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    return render_template(
        "camera_update.html",
        cameras=cameras,
        surv_types=surv_types,
        surv_zones=surv_zones,
        agencies=agencies,
        error=error,
        message=message,
        camera_id=camera_id,
        latitude=latitude,
        longitude=longitude,
        direction=direction,
        camera_type=camera_type,
        surv_type=surv_type,
        surv_zone=surv_zone,
        agency_id=agency_id,
    )

@app.route("/delete-camera", methods=["GET", "POST"])
def delete_camera():

    if request.method == "GET":
        return render_template("delete.html")

    
    # from html form: 
    camera_id = request.form.get("camera_id", "").strip()
    reason = request.form.get("reason", "").strip()
 
    result = None # to store response from stored procedure (transaction)
    error = None # to store potential error msgs
 
    # basic validation (procedure also enforces this but avoids extra DB call)
    if not camera_id or not reason:
        error = "Please enter both camera ID and reason for deletion."
        return render_template("delete.html", delete_error=error)
 
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
 
        # call ProcessCameraDeletion, returned in stored_results()
        cursor.callproc("ProcessCameraDeletion", (camera_id, reason))
 
        for stored_result in cursor.stored_results():
            result = stored_result.fetchone()
 
        conn.commit()
 
    except Error as e:
        # retrieves error msg from the transaction if exists, ohterwise default 
        error = e.msg if hasattr(e, "msg") else str(e)

    # final cleanup regardless of success/failure
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
 
    return render_template("delete.html", delete_result=result, delete_error=error)


# =================== ADMIN FUNCTIONALITIES =================== #
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        if password == config.ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_review"))  # placeholder target -- next page we build
        error = "Incorrect password."
    return render_template("admin_login.html", error=error)
 
 
@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("index"))

# ----------- ADMIN-ONLY PAGES ----------- #

@app.route("/admin/review", methods=["GET"])
@admin_required
def admin_review():
    # ?show=all shows every request regardless of status; default is
    # pending-only. Toggle link in the template flips this query param.
    show_all = request.args.get("show") == "all"
 
    requests = []
    error = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if show_all:
            cursor.execute(
                "SELECT deletionID, cameraID, reason, status, requested_at, completed_at "
                "FROM Deletion_Request "
                "ORDER BY requested_at DESC"
            )
        else:
            cursor.execute(
                "SELECT deletionID, cameraID, reason, status, requested_at, completed_at "
                "FROM Deletion_Request "
                "WHERE status = 'pending' "
                "ORDER BY requested_at"
            )
        requests = cursor.fetchall()
    except Error as e:
        error = e.msg if hasattr(e, "msg") else str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
    return render_template("admin_review.html", requests=requests, error=error, show_all=show_all)

@app.route("/admin/review-decision", methods=["POST"])
@admin_required
def admin_review_decision():
    deletion_id = request.form.get("deletion_id", "").strip()
    decision = request.form.get("decision", "").strip()  # 'accepted' or 'rejected'
    show_all = request.form.get("show_all", "") == "all"

    error = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.callproc("ReviewDeletionRequest", (deletion_id, decision))
        for stored_result in cursor.stored_results():
            stored_result.fetchall()  # drain the result set, not shown here
        conn.commit()
    except Error as e:
        error = e.msg if hasattr(e, "msg") else str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass

    if error:
        # re-fetch the list (respecting show_all) so the table doesn't
        # go blank -- same queries as admin_review()
        requests = []
        try:
            conn2 = get_db_connection()
            cursor2 = conn2.cursor(dictionary=True)
            if show_all:
                cursor2.execute(
                    "SELECT deletionID, cameraID, reason, status, requested_at, completed_at "
                    "FROM Deletion_Request "
                    "ORDER BY requested_at DESC"
                )
            else:
                cursor2.execute(
                    "SELECT deletionID, cameraID, reason, status, requested_at, completed_at "
                    "FROM Deletion_Request "
                    "WHERE status = 'pending' "
                    "ORDER BY requested_at"
                )
            requests = cursor2.fetchall()
        except Error:
            pass  # if this also fails, just show the original error with an empty table
        finally:
            try:
                cursor2.close()
                conn2.close()
            except Exception:
                pass
        return render_template("admin_review.html", requests=requests, error=error, show_all=show_all)

    return redirect(url_for("admin_review", show="all" if show_all else None))

@app.route("/admin/deleted-cameras", methods=["GET"])
@admin_required
def admin_deleted_cameras():
    cameras = []
    error = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT cameraID, latitude, longitude, surv_type, surv_zone, "
            "camera_type, deletion_reason, status, deleted_at "
            "FROM Deleted_Camera "
            "ORDER BY deleted_at DESC"
        )
        cameras = cursor.fetchall()
    except Error as e:
        error = e.msg if hasattr(e, "msg") else str(e)
    finally:
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
    return render_template("admin_deleted_cameras.html", cameras=cameras, error=error)



if __name__ == "__main__":
    app.run(debug=True)

