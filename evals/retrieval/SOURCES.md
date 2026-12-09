# Sources of the tool descriptions

build_catalog.py writes this file from selection.json. Do not edit it.

[catalog.json](catalog.json) has 50 tools from 17 MCP server packages on PyPI. Each tool keeps its name and its description as the source code of the package has them: the `description` argument of the tool registration if there is one, else the docstring of the tool function with its indentation (`ast.get_docstring(node, clean=False)`). No server code ran. Every tool has the input schema `{"type": "object", "properties": {}, "additionalProperties": false}`.

## Tools

| Tool | Server | Words | Source file and line of the tool function |
| --- | --- | ---: | --- |
| `manage_aws_athena_query_executions` | dataproc | 269 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/athena/athena_query_handler.py` line 64 |
| `manage_aws_athena_named_queries` | dataproc | 263 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/athena/athena_query_handler.py` line 493 |
| `create_data_processing_role` | dataproc | 281 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/commons/common_resource_handler.py` line 361 |
| `manage_aws_glue_databases` | dataproc | 241 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/data_catalog_handler.py` line 79 |
| `manage_aws_glue_tables` | dataproc | 234 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/data_catalog_handler.py` line 244 |
| `manage_aws_glue_sessions` | dataproc | 264 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/interactive_sessions_handler.py` line 66 |
| `manage_aws_glue_statements` | dataproc | 245 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/interactive_sessions_handler.py` line 512 |
| `manage_aws_glue_workflows` | dataproc | 219 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/worklows_handler.py` line 62 |
| `manage_aws_glue_triggers` | dataproc | 292 | awslabs.aws-dataprocessing-mcp-server 0.2.4: `awslabs/aws_dataprocessing_mcp_server/handlers/glue/worklows_handler.py` line 399 |
| `get_cloudwatch_logs` | eks | 289 | awslabs.eks-mcp-server 0.2.5: `awslabs/eks_mcp_server/cloudwatch_handler.py` line 86 |
| `add_inline_policy` | eks | 232 | awslabs.eks-mcp-server 0.2.5: `awslabs/eks_mcp_server/iam_handler.py` line 147 |
| `get_eks_insights` | eks | 217 | awslabs.eks-mcp-server 0.2.5: `awslabs/eks_mcp_server/insights_handler.py` line 60 |
| `manage_k8s_resource` | eks | 262 | awslabs.eks-mcp-server 0.2.5: `awslabs/eks_mcp_server/k8s_handler.py` line 384 |
| `dynamodb_data_model_schema_validator` | dynamodb | 261 | awslabs.dynamodb-mcp-server 2.1.11: `awslabs/dynamodb_mcp_server/server.py` line 241 |
| `dynamodb_data_model_validation` | dynamodb | 290 | awslabs.dynamodb-mcp-server 2.1.11: `awslabs/dynamodb_mcp_server/server.py` line 549 |
| `compute_performances_and_costs` | dynamodb | 233 | awslabs.dynamodb-mcp-server 2.1.11: `awslabs/dynamodb_mcp_server/server.py` line 654 |
| `generate_resources` | dynamodb | 205 | awslabs.dynamodb-mcp-server 2.1.11: `awslabs/dynamodb_mcp_server/server.py` line 758 |
| `get_recommended_metric_alarms` | cloudwatch | 268 | awslabs.cloudwatch-mcp-server 0.3.2: `awslabs/cloudwatch_mcp_server/cloudwatch_metrics/tools.py` line 799 |
| `analyze_metric` | cloudwatch | 220 | awslabs.cloudwatch-mcp-server 0.3.2: `awslabs/cloudwatch_mcp_server/cloudwatch_metrics/tools.py` line 1308 |
| `validate_ecs_express_mode_prerequisites` | ecs | 300 | awslabs.ecs-mcp-server 0.1.39: `awslabs/ecs_mcp_server/modules/express.py` line 115 |
| `delete_app` | ecs | 250 | awslabs.ecs-mcp-server 0.1.39: `awslabs/ecs_mcp_server/modules/express.py` line 244 |
| `describe-cache-engine-versions` | elasticache | 204 | awslabs.elasticache-mcp-server 0.2.4: `awslabs/elasticache_mcp_server/tools/misc/describe_cache_engine_versions.py` line 26 |
| `describe-events` | elasticache | 219 | awslabs.elasticache-mcp-server 0.2.4: `awslabs/elasticache_mcp_server/tools/misc/describe_events.py` line 27 |
| `create-serverless-cache` | elasticache | 299 | awslabs.elasticache-mcp-server 0.2.4: `awslabs/elasticache_mcp_server/tools/serverless/create.py` line 27 |
| `read_documentation` | awsdocs | 263 | awslabs.aws-documentation-mcp-server 1.2.8: `awslabs/aws_documentation_mcp_server/server_aws.py` line 143 |
| `recommend` | awsdocs | 262 | awslabs.aws-documentation-mcp-server 1.2.8: `awslabs/aws_documentation_mcp_server/server_aws.py` line 646 |
| `sam_build` | serverless | 294 | awslabs.aws-serverless-mcp-server 0.2.4: `awslabs/aws_serverless_mcp_server/tools/sam/sam_build.py` line 31 |
| `describe_schema` | serverless | 207 | awslabs.aws-serverless-mcp-server 0.2.4: `awslabs/aws_serverless_mcp_server/tools/schemas/describe_schema.py` line 32 |
| `import_parquet_to_table` | s3tables | 206 | awslabs.s3-tables-mcp-server 0.1.2: `awslabs/s3_tables_mcp_server/server.py` line 717 |
| `get_bucket_metadata_config` | s3tables | 264 | awslabs.s3-tables-mcp-server 0.1.2: `awslabs/s3_tables_mcp_server/server.py` line 794 |
| `SearchRelevantContent` | qindex | 267 | awslabs.amazon-qindex-mcp-server 0.1.2: `awslabs/amazon_qindex_mcp_server/server.py` line 320 |
| `transact` | dsql | 278 | awslabs.aurora-dsql-mcp-server 1.1.6: `awslabs/aurora_dsql_mcp_server/server.py` line 319 |
| `AgenticQueryKnowledgeBases` | bedrockkb | 257 | awslabs.bedrock-kb-retrieval-mcp-server 1.1.3: `awslabs/bedrock_kb_retrieval_mcp_server/server.py` line 205 |
| `get-billing-view` | billing | 287 | awslabs.billing-cost-management-mcp-server 0.0.48: `awslabs/billing_cost_management_mcp_server/tools/bvs_tools.py` line 86 |
| `manage_script_trigger` | workspace | 244 | workspace-mcp 2.10.0: `gappsscript/apps_script_tools.py` line 1842 |
| `manage_calendar` | workspace | 248 | workspace-mcp 2.10.0: `gcalendar/calendar_tools.py` line 2195 |
| `create_table_with_data` | workspace | 278 | workspace-mcp 2.10.0: `gdocs/docs_tools.py` line 2163 |
| `debug_table_structure` | workspace | 236 | workspace-mcp 2.10.0: `gdocs/docs_tools.py` line 2281 |
| `get_drive_file_content` | workspace | 216 | workspace-mcp 2.10.0: `gdrive/drive_tools.py` line 462 |
| `get_drive_file_download_url` | workspace | 261 | workspace-mcp 2.10.0: `gdrive/drive_tools.py` line 599 |
| `manage_drive_access` | workspace | 288 | workspace-mcp 2.10.0: `gdrive/drive_tools.py` line 2475 |
| `get_gmail_attachment_content` | workspace | 206 | workspace-mcp 2.10.0: `gmail/gmail_tools.py` line 2344 |
| `manage_gmail_filter` | workspace | 208 | workspace-mcp 2.10.0: `gmail/gmail_tools.py` line 4840 |
| `batch_modify_gmail_message_labels` | workspace | 204 | workspace-mcp 2.10.0: `gmail/gmail_tools.py` line 5154 |
| `read_sheet_values` | workspace | 206 | workspace-mcp 2.10.0: `gsheets/sheets_tools.py` line 241 |
| `manage_conditional_formatting` | workspace | 234 | workspace-mcp 2.10.0: `gsheets/sheets_tools.py` line 1150 |
| `render_page_to_image` | workspace | 209 | workspace-mcp 2.10.0: `gslides/slides_tools.py` line 291 |
| `update_proforma_form_answers` | atlassian | 278 | mcp-atlassian 0.24.9: `mcp_atlassian/servers/jira.py` line 4616 |
| `create_agent` | elevenlabs | 204 | elevenlabs-mcp 0.12.2: `elevenlabs_mcp/server.py` line 603 |
| `generate_video` | minimax | 246 | minimax-mcp 0.0.20: `minimax_mcp/server.py` line 322 |

## Packages and licenses

| Server | PyPI project | Version | Wheel SHA-256 | License | License files |
| --- | --- | --- | --- | --- | --- |
| dataproc | [awslabs.aws-dataprocessing-mcp-server](https://pypi.org/project/awslabs.aws-dataprocessing-mcp-server/0.2.4/) | 0.2.4 | `66f138bfb709def8f7792f96eb3efda934efcb51a8bccb1782584a35cae57d88` | Apache-2.0 | [LICENSE](licenses/awslabs.aws-dataprocessing-mcp-server/LICENSE), [NOTICE](licenses/awslabs.aws-dataprocessing-mcp-server/NOTICE) |
| eks | [awslabs.eks-mcp-server](https://pypi.org/project/awslabs.eks-mcp-server/0.2.5/) | 0.2.5 | `09e1056d6432a15f36d10aa542c363f065376ea57988cdaa59121b6d277d2671` | Apache-2.0 | [LICENSE](licenses/awslabs.eks-mcp-server/LICENSE), [NOTICE](licenses/awslabs.eks-mcp-server/NOTICE) |
| dynamodb | [awslabs.dynamodb-mcp-server](https://pypi.org/project/awslabs.dynamodb-mcp-server/2.1.11/) | 2.1.11 | `fba08b5ff50feacf6222f286122eb78124eba91b0e525b6166c3cc9b4d38eadd` | Apache-2.0 | [LICENSE](licenses/awslabs.dynamodb-mcp-server/LICENSE), [NOTICE](licenses/awslabs.dynamodb-mcp-server/NOTICE) |
| cloudwatch | [awslabs.cloudwatch-mcp-server](https://pypi.org/project/awslabs.cloudwatch-mcp-server/0.3.2/) | 0.3.2 | `06b874775f9074794ef7e3a8d26e41d0fe00d2453d2eb534d9cdebf696bda1b4` | Apache-2.0 | [LICENSE](licenses/awslabs.cloudwatch-mcp-server/LICENSE), [NOTICE](licenses/awslabs.cloudwatch-mcp-server/NOTICE) |
| ecs | [awslabs.ecs-mcp-server](https://pypi.org/project/awslabs.ecs-mcp-server/0.1.39/) | 0.1.39 | `1b3a0547eba2827ba22a7a90f09e70c4e9d01b92e8a90b7972d85148eb1c8861` | Apache-2.0 | none in the wheel |
| elasticache | [awslabs.elasticache-mcp-server](https://pypi.org/project/awslabs.elasticache-mcp-server/0.2.4/) | 0.2.4 | `0910677c1213cad312a418addac218151e1d0b3480cd7ae107e4745e0b0931a0` | Apache-2.0 | [LICENSE](licenses/awslabs.elasticache-mcp-server/LICENSE), [NOTICE](licenses/awslabs.elasticache-mcp-server/NOTICE) |
| awsdocs | [awslabs.aws-documentation-mcp-server](https://pypi.org/project/awslabs.aws-documentation-mcp-server/1.2.8/) | 1.2.8 | `8a7925c2f7596f4c4feacbb4e054bc0e9df57fc7056fbaad13d64d7248b4c1e4` | Apache-2.0 | [LICENSE](licenses/awslabs.aws-documentation-mcp-server/LICENSE), [NOTICE](licenses/awslabs.aws-documentation-mcp-server/NOTICE) |
| serverless | [awslabs.aws-serverless-mcp-server](https://pypi.org/project/awslabs.aws-serverless-mcp-server/0.2.4/) | 0.2.4 | `06d80b959694ba8898d1521ec8ac987d32b1aa9ff89150f8bd1ffd76bb377b41` | Apache-2.0 | none in the wheel |
| s3tables | [awslabs.s3-tables-mcp-server](https://pypi.org/project/awslabs.s3-tables-mcp-server/0.1.2/) | 0.1.2 | `e33cd0ee56a392782bb11cd25170272a189775ac6cd00d29245c1702be095186` | Apache-2.0 | [LICENSE](licenses/awslabs.s3-tables-mcp-server/LICENSE), [NOTICE](licenses/awslabs.s3-tables-mcp-server/NOTICE) |
| qindex | [awslabs.amazon-qindex-mcp-server](https://pypi.org/project/awslabs.amazon-qindex-mcp-server/0.1.2/) | 0.1.2 | `59a1a3a60149e112a10ca923b70ec2aeffb6558647b3b50f75dba2b22d17b16d` | Apache-2.0 | [LICENSE](licenses/awslabs.amazon-qindex-mcp-server/LICENSE), [NOTICE](licenses/awslabs.amazon-qindex-mcp-server/NOTICE) |
| dsql | [awslabs.aurora-dsql-mcp-server](https://pypi.org/project/awslabs.aurora-dsql-mcp-server/1.1.6/) | 1.1.6 | `734d15adfad07ad5034b95dd99f3298ff9ad159e0d9d9e15dcd51d5dcf98138b` | Apache-2.0 | [LICENSE](licenses/awslabs.aurora-dsql-mcp-server/LICENSE), [NOTICE](licenses/awslabs.aurora-dsql-mcp-server/NOTICE) |
| bedrockkb | [awslabs.bedrock-kb-retrieval-mcp-server](https://pypi.org/project/awslabs.bedrock-kb-retrieval-mcp-server/1.1.3/) | 1.1.3 | `2b02104ea3930894e2061e070725e76388a565ce2f230f04ab6b6d5286b97e92` | Apache-2.0 | [LICENSE](licenses/awslabs.bedrock-kb-retrieval-mcp-server/LICENSE), [NOTICE](licenses/awslabs.bedrock-kb-retrieval-mcp-server/NOTICE) |
| billing | [awslabs.billing-cost-management-mcp-server](https://pypi.org/project/awslabs.billing-cost-management-mcp-server/0.0.48/) | 0.0.48 | `52f8c1b8952940733a0fd5361ed0e303c61526301fe7ecde98ccb29a331e3d91` | Apache-2.0 | [LICENSE](licenses/awslabs.billing-cost-management-mcp-server/LICENSE), [NOTICE](licenses/awslabs.billing-cost-management-mcp-server/NOTICE) |
| workspace | [workspace-mcp](https://pypi.org/project/workspace-mcp/2.10.0/) | 2.10.0 | `2669e9d28e805e769db1f46f4ef475d047cf59a1db204b6e5d957920ee3a3fa3` | MIT | [LICENSE](licenses/workspace-mcp/LICENSE) |
| atlassian | [mcp-atlassian](https://pypi.org/project/mcp-atlassian/0.24.9/) | 0.24.9 | `72d5ffdfa4ace8c4fb6dbfcbb6eb44d3c0991f4cc34fecdaf1e97b01baaf387c` | MIT | [LICENSE](licenses/mcp-atlassian/LICENSE) |
| elevenlabs | [elevenlabs-mcp](https://pypi.org/project/elevenlabs-mcp/0.12.2/) | 0.12.2 | `91818f25eb5134925fdd50217d4ab9597b5cc18227a769c22123387e036b96e1` | MIT | [LICENSE](licenses/elevenlabs-mcp/LICENSE) |
| minimax | [minimax-mcp](https://pypi.org/project/minimax-mcp/0.0.20/) | 0.0.20 | `637a39be924877ad5d51f1da025cce875c3cb35a3853cad1c65a4a6de88f935f` | MIT | [LICENSE](licenses/minimax-mcp/LICENSE) |
