# Similarity of the catalog tools

similarity.py writes this file from catalog.json. Do not edit it.

The 50 tools make 1225 pairs. The most similar pair scores 0.581 (`manage_aws_glue_databases` and `manage_aws_glue_tables`), the median pair 0.033, and the least similar pair 0.0029 (`batch_modify_gmail_message_labels` and `manage_aws_glue_triggers`).

| Tier | Nearest-neighbor score | Tools |
| --- | --- | ---: |
| near_duplicate | 0.30 or more | 20 |
| related | 0.15 or more, under 0.30 | 18 |
| isolated | under 0.15 | 12 |

## Pair scores

Each mark is 10 pairs or part of 10 pairs.

```
0.00-0.05   876 ########################################################################################
0.05-0.10   255 ##########################
0.10-0.15    55 ######
0.15-0.20    16 ##
0.20-0.25     9 #
0.25-0.30     4 #
0.30-0.35     2 #
0.35-0.40     1 #
0.40-0.45     4 #
0.45-0.50     2 #
0.50-0.55     0 
0.55-0.60     1 #
```

## Nearest neighbors

| Tool | Server | Tier | Nearest neighbor | Score |
| --- | --- | --- | --- | ---: |
| `manage_aws_glue_databases` | dataproc | near_duplicate | `manage_aws_glue_tables` | 0.581 |
| `manage_aws_glue_tables` | dataproc | near_duplicate | `manage_aws_glue_databases` | 0.581 |
| `manage_aws_athena_named_queries` | dataproc | near_duplicate | `manage_aws_athena_query_executions` | 0.465 |
| `manage_aws_athena_query_executions` | dataproc | near_duplicate | `manage_aws_athena_named_queries` | 0.465 |
| `add_inline_policy` | eks | near_duplicate | `create_data_processing_role` | 0.459 |
| `create_data_processing_role` | dataproc | near_duplicate | `add_inline_policy` | 0.459 |
| `dynamodb_data_model_validation` | dynamodb | near_duplicate | `generate_resources` | 0.443 |
| `generate_resources` | dynamodb | near_duplicate | `dynamodb_data_model_validation` | 0.443 |
| `manage_aws_glue_sessions` | dataproc | near_duplicate | `manage_aws_glue_statements` | 0.405 |
| `manage_aws_glue_statements` | dataproc | near_duplicate | `manage_aws_glue_sessions` | 0.405 |
| `analyze_metric` | cloudwatch | near_duplicate | `get_recommended_metric_alarms` | 0.403 |
| `get_recommended_metric_alarms` | cloudwatch | near_duplicate | `analyze_metric` | 0.403 |
| `delete_app` | ecs | near_duplicate | `validate_ecs_express_mode_prerequisites` | 0.401 |
| `validate_ecs_express_mode_prerequisites` | ecs | near_duplicate | `delete_app` | 0.401 |
| `describe-cache-engine-versions` | elasticache | near_duplicate | `describe-events` | 0.371 |
| `describe-events` | elasticache | near_duplicate | `describe-cache-engine-versions` | 0.371 |
| `create_table_with_data` | workspace | near_duplicate | `debug_table_structure` | 0.328 |
| `debug_table_structure` | workspace | near_duplicate | `create_table_with_data` | 0.328 |
| `manage_calendar` | workspace | near_duplicate | `manage_drive_access` | 0.301 |
| `manage_drive_access` | workspace | near_duplicate | `manage_calendar` | 0.301 |
| `manage_aws_glue_triggers` | dataproc | related | `manage_aws_glue_workflows` | 0.295 |
| `manage_aws_glue_workflows` | dataproc | related | `manage_aws_glue_triggers` | 0.295 |
| `get_drive_file_download_url` | workspace | related | `get_gmail_attachment_content` | 0.265 |
| `get_gmail_attachment_content` | workspace | related | `get_drive_file_download_url` | 0.265 |
| `get_drive_file_content` | workspace | related | `get_drive_file_download_url` | 0.252 |
| `dynamodb_data_model_schema_validator` | dynamodb | related | `dynamodb_data_model_validation` | 0.233 |
| `read_documentation` | awsdocs | related | `recommend` | 0.226 |
| `recommend` | awsdocs | related | `read_documentation` | 0.226 |
| `manage_script_trigger` | workspace | related | `manage_aws_glue_triggers` | 0.210 |
| `get_cloudwatch_logs` | eks | related | `manage_k8s_resource` | 0.205 |
| `manage_k8s_resource` | eks | related | `get_cloudwatch_logs` | 0.205 |
| `transact` | dsql | related | `manage_aws_athena_query_executions` | 0.197 |
| `create-serverless-cache` | elasticache | related | `describe-cache-engine-versions` | 0.181 |
| `batch_modify_gmail_message_labels` | workspace | related | `manage_gmail_filter` | 0.163 |
| `manage_gmail_filter` | workspace | related | `batch_modify_gmail_message_labels` | 0.163 |
| `manage_conditional_formatting` | workspace | related | `read_sheet_values` | 0.161 |
| `read_sheet_values` | workspace | related | `manage_conditional_formatting` | 0.161 |
| `compute_performances_and_costs` | dynamodb | related | `dynamodb_data_model_validation` | 0.151 |
| `import_parquet_to_table` | s3tables | isolated | `manage_aws_glue_tables` | 0.143 |
| `get_eks_insights` | eks | isolated | `get_cloudwatch_logs` | 0.140 |
| `describe_schema` | serverless | isolated | `dynamodb_data_model_schema_validator` | 0.138 |
| `get_bucket_metadata_config` | s3tables | isolated | `import_parquet_to_table` | 0.133 |
| `SearchRelevantContent` | qindex | isolated | `read_documentation` | 0.120 |
| `render_page_to_image` | workspace | isolated | `get_drive_file_content` | 0.119 |
| `update_proforma_form_answers` | atlassian | isolated | `describe-events` | 0.103 |
| `create_agent` | elevenlabs | isolated | `generate_video` | 0.099 |
| `generate_video` | minimax | isolated | `create_agent` | 0.099 |
| `get-billing-view` | billing | isolated | `get_bucket_metadata_config` | 0.097 |
| `sam_build` | serverless | isolated | `manage_script_trigger` | 0.091 |
| `AgenticQueryKnowledgeBases` | bedrockkb | isolated | `SearchRelevantContent` | 0.086 |
