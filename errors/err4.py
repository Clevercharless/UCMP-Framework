You can add Fill Rate (%) as an additional column-level validation check for both Azure and AWS.

For your migration validation framework, I recommend calculating fill rate as:

\\text{Fill Rate (\\%)} = \\frac{\\text{Non-Null Records}}{\\text{Total Records}} \\times 100

Example:

| Metric           | Azure  | AWS    |
| ---------------- | ------ | ------ |
| Total Records    | 10,000 | 10,000 |
| Null Records     | 500    | 1,000  |
| Non-Null Records | 9,500  | 9,000  |
| Fill Rate        | 95%    | 90%    |
| Status           | FAIL   | FAIL   |

The validation should compare Azure and AWS fill rates for every common column.

### Changes required in your existing code

You don't need to rewrite the entire framework. Make the following modifications.

### 1\. Update CHECKS

Replace your existing CHECKS configuration:

```python
CHECKS = [
    "Null Count",
    "Distinct Count",
    "White Space",
    "Min Value",
    "Max Value",
    "Fill Rate"
]
```

### 2\. Update calculate_column_metrics()

Replace your existing function with this version.

```python
def calculate_column_metrics(
    df,
    columns,
    include_sums=False,
    total_count=None
):

    """
    Calculates column metrics in one Spark aggregation.

    Metrics:
    - Null Count
    - Distinct Count
    - White Space
    - Min Value
    - Max Value
    - Fill Rate
    - SUM for configured numeric columns
    """

    expressions = []

    for column in columns:

        col_ref = F.col(column)

        string_ref = col_ref.cast("string")

        expressions.extend([

            F.count(
                F.when(col_ref.isNull(), 1)
            ).alias(f"{column}__null"),

            F.countDistinct(
                col_ref
            ).alias(f"{column}__distinct"),

            F.count(
                F.when(
                    col_ref.isNotNull()
                    & (string_ref != F.trim(string_ref)),
                    1
                )
            ).alias(f"{column}__whitespace"),

            F.min(
                col_ref
            ).alias(f"{column}__min"),

            F.max(
                col_ref
            ).alias(f"{column}__max")

        ])

        if include_sums and column in AGGREGATION_COLUMNS:

            if isinstance(
                df.schema[column].dataType,
                NumericType
            ):

                expressions.append(
                    F.sum(col_ref).alias(
                        f"{column}__sum"
                    )
                )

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

        # ------------------------------------------------
        # FILL RATE
        # ------------------------------------------------

        if total_count is not None and total_count > 0:

            non_null_count = total_count - null_count

            fill_rate = (
                non_null_count / total_count
            ) * 100

        else:

            fill_rate = None

        metrics[("fill_rate", column)] = fill_rate

        if include_sums:

            metrics[("sum", column)] = result.get(
                f"{column}__sum"
            )

    return metrics
```

### 3\. Update run_column_validation()

Replace your existing `run_column_validation()` function with this:

```python
def run_column_validation(
    pair_name,
    azure_df,
    aws_df,
    azure_count,
    aws_count
):

    azure_columns = azure_df.columns
    aws_columns = aws_df.columns

    common_columns = [
        c for c in azure_columns if c in aws_columns
    ]

    # Calculate metrics for both sources.

    azure_metrics = calculate_column_metrics(
        azure_df,
        common_columns,
        include_sums=True,
        total_count=azure_count
    )

    aws_metrics = calculate_column_metrics(
        aws_df,
        common_columns,
        include_sums=True,
        total_count=aws_count
    )

    failed_check_count = 0

    for column in common_columns:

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

            # FILL RATE VALIDATION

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

        row["Status"] = (
            "FAIL" if failed_checks else "PASS"
        )

        row["Failed Checks"] = ", ".join(failed_checks)

        all_column_reports.append(row)

    return failed_check_count
```

### 4\. Update the main validation loop

Find this section:

```python
failed_column_checks = run_column_validation(
    pair_name,
    azure_df,
    aws_df
)
```

Replace it with:

```python
failed_column_checks = run_column_validation(
    pair_name,
    azure_df,
    aws_df,
    azure_count,
    aws_count
)
```

Also, update the two `calculate_column_metrics()` calls in your main loop to pass the respective record counts:

```python
azure_metrics = calculate_column_metrics(
    azure_df,
    sorted(common_columns),
    include_sums=True,
    total_count=azure_count
)

aws_metrics = calculate_column_metrics(
    aws_df,
    sorted(common_columns),
    include_sums=True,
    total_count=aws_count
)
```

### Expected Excel report

Your `Column_Validation` sheet will now contain:

| File_Name        | Column           | Null Count Azure | Null Count AWS | Distinct Count Azure | Distinct Count AWS | White Space Azure | White Space AWS | Min Value Azure | Min Value AWS | Max Value Azure | Max Value AWS | Fill Rate Azure | Fill Rate AWS | Status | Failed Checks         |
| ---------------- | ---------------- | ---------------- | -------------- | -------------------- | ------------------ | ----------------- | --------------- | --------------- | ------------- | --------------- | ------------- | --------------- | ------------- | ------ | --------------------- |
| Disbursal_Report | DISBURSAL_AMOUNT | 10               | 10             | 500                  | 500                | 0                 | 0               | 1000            | 1000          | 50000           | 50000         | 99.90           | 99.90         | PASS   |                       |
| Disbursal_Report | CUSTOMER_ID      | 0                | 100            | 1000                 | 900                | 0                 | 0               | 100             | 100           | 999             | 999           | 100.00          | 99.00         | FAIL   | Null Count, Fill Rate |

Backward-compatible report structure

Important considerations:

* Fill rate is calculated independently for Azure and AWS using their respective record counts.

* Fill rate is expressed as a percentage between 0 and 100.

* An empty dataset returns a blank fill rate rather than an assumed 100%.

* Your existing `column_total = len(column_results) * len(CHECKS)` automatically accommodates the sixth check.

* Fill rate is mathematically related to null count. Both are useful in the report because null count shows the actual missing records, while fill rate makes completeness easier to understand.

One additional correction: Your main loop calls `normalize_dataframe_columns()`, but the function defined earlier in your code is named `sanitize_dataframe_columns()`. Make sure these names match, otherwise execution will fail with `NameError`.
