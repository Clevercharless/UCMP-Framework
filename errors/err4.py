
# ============================================================
# 1. IMPORTS
# ============================================================

import re
import os
import logging

from datetime import datetime
from decimal import Decimal

import pandas as pd

from pyspark.sql import functions as F
from pyspark.sql.types import NumericType
from pyspark.storagelevel import StorageLevel


# ============================================================
# 2. REPORT CONFIGURATION
# ============================================================

REPORT_BASE_PATH = (
    "/Workspace/Users/charless.binny@poonawallafincorp.com/"
    "validation/Validation_Reports"
)

RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")

EXECUTION_TIMESTAMP = datetime.now().strftime(
    "%Y-%m-%d %H:%M:%S"
)

REPORT_FILE = os.path.join(
    REPORT_BASE_PATH,
    f"Validation_Report_{RUN_TIMESTAMP}.xlsx"
)

os.makedirs(REPORT_BASE_PATH, exist_ok=True)


# ============================================================
# 3. VALIDATION CONFIGURATION
# ============================================================

DELIMITER = ","

CHECKS = [
    "Null Count",
    "Distinct Count",
    "White Space",
    "Min Value",
    "Max Value",
    "Fill Rate"
]

# Configure aggregation columns here.
AGGREGATION_COLUMNS = [
    "DISBURSAL_AMOUNT"
]

# Relative numeric comparison tolerance.
NUMERIC_TOLERANCE = 1e-9

# Compare column names in original order.
STRICT_COLUMN_ORDER = True

# Continue processing other file pairs if one pair fails.
CONTINUE_ON_ERROR = True


# ============================================================
# 4. FILE PAIRS
# ============================================================

FILE_PAIRS = [

    {
        "name": "CCA_Disbursal_disbursal_tracking_report",

        "azure": (
            "/Workspace/Users/charless.binny@poonawallafincorp.com/"
            "validation/Validation_files/"
            "CCA_Disbursal_disbursal_tracking_report.csv"
        ),

        "aws": (
            "s3://bkt-dl-raw-prod-tableau-apps-aps1/"
            "qlik_apps/MD_Disbursal_RealTime/archive/"
            "2026-11-09/CCA_Disbursal_disbursal_tracking_report.csv"
        )
    }

]


# ============================================================
# 5. LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("DatabricksValidation")


# ============================================================
# 6. GLOBAL REPORT COLLECTIONS
# ============================================================

all_general_reports = []
all_column_reports = []
all_summary_reports = []


# ============================================================
# 7. COLUMN NAME SANITIZATION
# ============================================================

def sanitize_column_name(column_name):

    name = re.sub(
        r"[^A-Za-z0-9_]",
        "_",
        column_name.strip()
    )

    name = re.sub(r"_+", "_", name)

    return name.strip("_")


def sanitize_dataframe_columns(df):

    new_columns = [
        sanitize_column_name(c)
        for c in df.columns
    ]

    if len(new_columns) != len(set(new_columns)):
        raise ValueError(
            "Column name sanitization created duplicate column names."
        )

    return df.toDF(*new_columns)


# ============================================================
# 8. HELPER FUNCTIONS
# ============================================================

def safe_value(value):

    if value is None:
        return None

    if isinstance(value, Decimal):
        return float(value)

    return value


def values_equal(a, b):

    if a is None and b is None:
        return True

    if a is None or b is None:
        return False

    if isinstance(a, (int, float, Decimal)) and isinstance(
        b, (int, float, Decimal)
    ):

        return abs(float(a) - float(b)) <= NUMERIC_TOLERANCE

    return a == b


def calculate_difference(azure_value, aws_value):

    """
    Numeric difference = Azure - AWS.
    Non-numeric values return None.
    """

    if (
        isinstance(azure_value, (int, float, Decimal))
        and isinstance(aws_value, (int, float, Decimal))
    ):

        return float(azure_value) - float(aws_value)

    return None


def calculate_difference_percentage(azure_value, aws_value):

    if azure_value is None or aws_value is None:
        return None

    if not isinstance(
        azure_value, (int, float, Decimal)
    ):
        return None

    if not isinstance(
        aws_value, (int, float, Decimal)
    ):
        return None

    if float(azure_value) == 0:
        return 0.0 if float(aws_value) == 0 else None

    return (
        (float(azure_value) - float(aws_value))
        / abs(float(azure_value))
    ) * 100


def get_status(azure_value, aws_value):

    return "PASS" if values_equal(
        azure_value, aws_value
    ) else "FAIL"


def add_general_result(
    pair_name,
    validation_type,
    azure_value,
    aws_value,
    status=None
):

    if status is None:
        status = get_status(azure_value, aws_value)

    difference = calculate_difference(
        azure_value,
        aws_value
    )

    all_general_reports.append({

        "File_Name": pair_name,

        "Validation Type": validation_type,

        "Azure": str(azure_value) if azure_value is not None else "",

        "AWS": str(aws_value) if aws_value is not None else "",

        "Status": status,

        "Difference": difference

    })


# ============================================================
# 9. DATAFRAME READING
# ============================================================

def read_source_file(file_path):

    return (
        spark.read
        .option("header", True)
        .option("inferSchema", True)
        .option("delimiter", DELIMITER)
        .csv(file_path)
    )


# ============================================================
# 10. COLUMN METADATA
# ============================================================

def get_numeric_columns(df):

    return {

        field.name

        for field in df.schema.fields

        if isinstance(field.dataType, NumericType)

    }


# ============================================================
# 11. SINGLE-PASS COLUMN METRICS
# ============================================================

def calculate_column_metrics(
    df,
    columns,
    include_sums=False,
    total_count=None
):

    """
    Calculates all column metrics in one Spark aggregation.

    Metrics:
    - Null Count
    - Distinct Count
    - White Space
    - Min Value
    - Max Value
    - Fill Rate
    - SUM for configured numeric columns
    """

    if not columns:
        return {}

    expressions = []

    for column in columns:

        col_ref = F.col(column)

        string_ref = col_ref.cast("string")

        expressions.extend([

            # NULL COUNT
            F.count(
                F.when(col_ref.isNull(), 1)
            ).alias(f"{column}__null"),

            # DISTINCT COUNT
            F.countDistinct(
                col_ref
            ).alias(f"{column}__distinct"),

            # WHITE SPACE COUNT
            F.count(
                F.when(
                    col_ref.isNotNull()
                    & (string_ref != F.trim(string_ref)),
                    1
                )
            ).alias(f"{column}__whitespace"),

            # MIN VALUE
            F.min(
                col_ref
            ).alias(f"{column}__min"),

            # MAX VALUE
            F.max(
                col_ref
            ).alias(f"{column}__max")

        ])

        # SUM FOR CONFIGURED NUMERIC COLUMNS
        if (
            include_sums
            and column in AGGREGATION_COLUMNS
            and isinstance(
                df.schema[column].dataType,
                NumericType
            )
        ):

            expressions.append(
                F.sum(col_ref).alias(
                    f"{column}__sum"
                )
            )

    # Execute one aggregation action.
    result = df.agg(*expressions).first().asDict()

    metrics = {}

    for column in columns:

        null_count = result.get(
            f"{column}__null"
        )

        metrics[("null", column)] = null_count

        metrics[("distinct", column)] = result.get(
            f"{column}__distinct"
        )

        metrics[("whitespace", column)] = result.get(
            f"{column}__whitespace"
        )

        metrics[("min", column)] = result.get(
            f"{column}__min"
        )

        metrics[("max", column)] = result.get(
            f"{column}__max"
        )

        # ----------------------------------------------------
        # FILL RATE CALCULATION
        # ----------------------------------------------------

        if total_count is not None and total_count > 0:

            non_null_count = total_count - null_count

            fill_rate = (
                non_null_count / total_count
            ) * 100

        else:

            fill_rate = None

        metrics[("fill_rate", column)] = fill_rate

        # ----------------------------------------------------
        # AGGREGATION SUM
        # ----------------------------------------------------

        metrics[("sum", column)] = result.get(
            f"{column}__sum"
        )

    return metrics


# ============================================================
# 12. GENERAL VALIDATION
# ============================================================

def run_general_validation(
    pair_name,
    azure_df,
    aws_df,
    azure_count,
    aws_count,
    azure_metrics,
    aws_metrics
):

    # --------------------------------------------------------
    # RECORD COUNT
    # --------------------------------------------------------

    add_general_result(
        pair_name,
        "Record Count",
        azure_count,
        aws_count
    )

    # --------------------------------------------------------
    # COLUMN COUNT
    # --------------------------------------------------------

    add_general_result(
        pair_name,
        "Column Count",
        len(azure_df.columns),
        len(aws_df.columns)
    )

    # --------------------------------------------------------
    # COLUMN NAMES
    # --------------------------------------------------------

    azure_columns = azure_df.columns
    aws_columns = aws_df.columns

    if STRICT_COLUMN_ORDER:

        add_general_result(
            pair_name,
            "Column Names",
            ",".join(azure_columns),
            ",".join(aws_columns)
        )

    else:

        add_general_result(
            pair_name,
            "Column Names",
            ",".join(sorted(azure_columns)),
            ",".join(sorted(aws_columns))
        )

    # --------------------------------------------------------
    # SCHEMA
    # --------------------------------------------------------

    azure_schema = str(azure_df.dtypes)
    aws_schema = str(aws_df.dtypes)

    add_general_result(
        pair_name,
        "Schema",
        azure_schema,
        aws_schema
    )

    # --------------------------------------------------------
    # DUPLICATE ROWS
    # --------------------------------------------------------

    azure_distinct_count = (
        azure_df.dropDuplicates().count()
    )

    aws_distinct_count = (
        aws_df.dropDuplicates().count()
    )

    azure_duplicates = azure_count - azure_distinct_count
    aws_duplicates = aws_count - aws_distinct_count

    add_general_result(
        pair_name,
        "Duplicate Rows",
        azure_duplicates,
        aws_duplicates
    )

    # --------------------------------------------------------
    # AGGREGATION VALIDATION
    # --------------------------------------------------------

    azure_numeric = get_numeric_columns(azure_df)
    aws_numeric = get_numeric_columns(aws_df)

    common_columns = set(azure_df.columns).intersection(
        set(aws_df.columns)
    )

    for column in AGGREGATION_COLUMNS:

        if column not in common_columns:

            logger.warning(
                "Aggregation column missing: %s | %s",
                pair_name,
                column
            )

            continue

        if (
            column not in azure_numeric
            or column not in aws_numeric
        ):

            logger.warning(
                "Skipping non-numeric aggregation column: %s",
                column
            )

            continue

        azure_sum = azure_metrics.get(
            ("sum", column)
        )

        aws_sum = aws_metrics.get(
            ("sum", column)
        )

        difference = calculate_difference(
            azure_sum,
            aws_sum
        )

        difference_percentage = calculate_difference_percentage(
            azure_sum,
            aws_sum
        )

        status = get_status(
            azure_sum,
            aws_sum
        )

        all_general_reports.append({

            "File_Name": pair_name,

            "Validation Type": f"Aggregation - {column}",

            "Azure": str(azure_sum) if azure_sum is not None else "",

            "AWS": str(aws_sum) if aws_sum is not None else "",

            "Difference": difference,

            "Difference Percentage": difference_percentage,

            "Status": status

        })


# ============================================================
# 13. COLUMN VALIDATION
# ============================================================

def run_column_validation(
    pair_name,
    azure_df,
    aws_df,
    azure_metrics,
    aws_metrics
):

    azure_columns = azure_df.columns
    aws_columns = aws_df.columns

    common_columns = [
        c for c in azure_columns if c in aws_columns
    ]

    failed_check_count = 0

    for column in common_columns:

        # ----------------------------------------------------
        # COLLECT METRICS
        # ----------------------------------------------------

        results = {

            "Null Count": (
                azure_metrics[("null", column)],
                aws_metrics[("null", column)]
            ),

            "Distinct Count": (
                azure_metrics[("distinct", column)],
                aws_metrics[("distinct", column)]
            ),

            "White Space": (
                azure_metrics[("whitespace", column)],
                aws_metrics[("whitespace", column)]
            ),

            "Min Value": (
                azure_metrics[("min", column)],
                aws_metrics[("min", column)]
            ),

            "Max Value": (
                azure_metrics[("max", column)],
                aws_metrics[("max", column)]
            ),

            # FILL RATE
            "Fill Rate": (
                azure_metrics[("fill_rate", column)],
                aws_metrics[("fill_rate", column)]
            )

        }

        failed_checks = []

        row = {

            "File_Name": pair_name,

            "Column": column

        }

        # ----------------------------------------------------
        # COMPARE AZURE AND AWS
        # ----------------------------------------------------

        for check_name, (azure_value, aws_value) in results.items():

            row[f"{check_name} Azure"] = safe_value(
                azure_value
            )

            row[f"{check_name} AWS"] = safe_value(
                aws_value
            )

            if not values_equal(
                azure_value,
                aws_value
            ):

                failed_checks.append(check_name)

                failed_check_count += 1

        # ----------------------------------------------------
        # COLUMN STATUS
        # ----------------------------------------------------

        row["Status"] = (
            "FAIL" if failed_checks else "PASS"
        )

        row["Failed Checks"] = ", ".join(failed_checks)

        all_column_reports.append(row)

    return failed_check_count


# ============================================================
# 14. MAIN VALIDATION LOOP
# ============================================================

for pair in FILE_PAIRS:

    pair_name = pair["name"]

    logger.info(
        "Starting validation: %s",
        pair_name
    )

    azure_df = None
    aws_df = None

    try:

        # ----------------------------------------------------
        # READ DATA
        # ----------------------------------------------------

        azure_df = read_source_file(
            pair["azure"]
        )

        aws_df = read_source_file(
            pair["aws"]
        )

        # ----------------------------------------------------
        # NORMALIZE COLUMN NAMES
        # ----------------------------------------------------

        azure_df = sanitize_dataframe_columns(
            azure_df
        )

        aws_df = sanitize_dataframe_columns(
            aws_df
        )

        # ----------------------------------------------------
        # CACHE DATAFRAMES
        # ----------------------------------------------------

        azure_df = azure_df.persist(
            StorageLevel.MEMORY_AND_DISK
        )

        aws_df = aws_df.persist(
            StorageLevel.MEMORY_AND_DISK
        )

        # ----------------------------------------------------
        # RECORD COUNTS
        # ----------------------------------------------------

        azure_count = azure_df.count()

        aws_count = aws_df.count()

        # ----------------------------------------------------
        # COLUMN MATCHING
        # ----------------------------------------------------

        azure_column_set = set(
            azure_df.columns
        )

        aws_column_set = set(
            aws_df.columns
        )

        common_columns = azure_column_set.intersection(
            aws_column_set
        )

        missing_azure = (
            aws_column_set - azure_column_set
        )

        missing_aws = (
            azure_column_set - aws_column_set
        )

        if missing_azure or missing_aws:

            logger.warning(
                "Column mismatch for %s | Missing in Azure: %s | "
                "Missing in AWS: %s",
                pair_name,
                missing_azure,
                missing_aws
            )

        # ----------------------------------------------------
        # CALCULATE METRICS
        # ----------------------------------------------------

        # Metrics calculated once per source and reused
        # in general and column validations.

        matched_columns = [
            c for c in azure_df.columns
            if c in aws_column_set
        ]

        azure_metrics = calculate_column_metrics(
            azure_df,
            matched_columns,
            include_sums=True,
            total_count=azure_count
        )

        aws_metrics = calculate_column_metrics(
            aws_df,
            matched_columns,
            include_sums=True,
            total_count=aws_count
        )

        # ----------------------------------------------------
        # GENERAL VALIDATION
        # ----------------------------------------------------

        run_general_validation(
            pair_name,
            azure_df,
            aws_df,
            azure_count,
            aws_count,
            azure_metrics,
            aws_metrics
        )

        # ----------------------------------------------------
        # COLUMN VALIDATION
        # ----------------------------------------------------

        failed_column_checks = run_column_validation(
            pair_name,
            azure_df,
            aws_df,
            azure_metrics,
            aws_metrics
        )

        # ----------------------------------------------------
        # SUMMARY CALCULATION
        # ----------------------------------------------------

        general_results = [
            row for row in all_general_reports
            if row["File_Name"] == pair_name
        ]

        column_results = [
            row for row in all_column_reports
            if row["File_Name"] == pair_name
        ]

        general_failed = sum(
            1 for row in general_results
            if row["Status"] == "FAIL"
        )

        general_total = len(general_results)

        # Six checks per common column.
        column_total = (
            len(column_results) * len(CHECKS)
        )

        total_checks = (
            general_total + column_total
        )

        failed_checks = (
            general_failed + failed_column_checks
        )

        passed_checks = (
            total_checks - failed_checks
        )

        overall_result = (
            "PASS" if failed_checks == 0 else "FAIL"
        )

        all_summary_reports.append({

            "File Name": pair_name,

            "Total Checks": total_checks,

            "Passed": passed_checks,

            "Failed": failed_checks,

            "Overall Result": overall_result,

            "Execution Timestamp": EXECUTION_TIMESTAMP

        })

        logger.info(
            "Completed: %s | Total: %s | Passed: %s | Failed: %s",
            pair_name,
            total_checks,
            passed_checks,
            failed_checks
        )

    except Exception as e:

        logger.exception(
            "Validation failed for %s",
            pair_name
        )

        all_summary_reports.append({

            "File Name": pair_name,

            "Total Checks": 0,

            "Passed": 0,

            "Failed": 0,

            "Overall Result": "ERROR",

            "Execution Timestamp": EXECUTION_TIMESTAMP

        })

        all_general_reports.append({

            "File_Name": pair_name,

            "Validation Type": "Execution Error",

            "Azure": "",

            "AWS": "",

            "Status": "ERROR",

            "Difference": None,

            "Error Message": str(e)

        })

        if not CONTINUE_ON_ERROR:
            raise

    finally:

        if azure_df is not None:
            azure_df.unpersist(blocking=False)

        if aws_df is not None:
            aws_df.unpersist(blocking=False)


# ============================================================
# 15. FINAL REPORT CONSOLIDATION
# ============================================================

general_pdf = pd.DataFrame(
    all_general_reports
)

column_pdf = pd.DataFrame(
    all_column_reports
)

summary_pdf = pd.DataFrame(
    all_summary_reports
)


# ============================================================
# 16. EXCEL EXPORT
# ============================================================

with pd.ExcelWriter(
    REPORT_FILE,
    engine="openpyxl"
) as writer:

    # SUMMARY SHEET
    summary_pdf.to_excel(
        writer,
        sheet_name="Summary",
        index=False
    )

    # GENERAL VALIDATION SHEET
    general_pdf.to_excel(
        writer,
        sheet_name="General_Validation",
        index=False
    )

    # COLUMN VALIDATION SHEET
    column_pdf.to_excel(
        writer,
        sheet_name="Column_Validation",
        index=False
    )

    # --------------------------------------------------------
    # EXCEL FORMATTING
    # --------------------------------------------------------

    workbook = writer.book

    for worksheet in workbook.worksheets:

        worksheet.freeze_panes = "A2"

        worksheet.auto_filter.ref = (
            worksheet.dimensions
        )

        for column_cells in worksheet.columns:

            max_length = 0

            column_letter = (
                column_cells[0].column_letter
            )

            for cell in column_cells:

                if cell.value is not None:

                    max_length = max(
                        max_length,
                        len(str(cell.value))
                    )

            worksheet.column_dimensions[
                column_letter
            ].width = min(
                max_length + 3,
                50
            )


# ============================================================
# 17. EXECUTION SUMMARY
# ============================================================

logger.info("=" * 60)

logger.info("VALIDATION EXECUTION COMPLETED")

logger.info(
    "Total File Pairs: %s",
    len(FILE_PAIRS)
)

logger.info(
    "Successful: %s",
    sum(
        1 for r in all_summary_reports
        if r["Overall Result"] in ("PASS", "FAIL")
    )
)

logger.info(
    "Errors: %s",
    sum(
        1 for r in all_summary_reports
        if r["Overall Result"] == "ERROR"
    )
)

logger.info(
    "Excel Report: %s",
    REPORT_FILE
)

logger.info("=" * 60)

print(
    f"\nFINAL REPORT GENERATED: {REPORT_FILE}"
)
