from aws_cdk import (
    CfnOutput,
    RemovalPolicy,
    Stack,
    aws_dynamodb as dynamodb,
    aws_s3 as s3,
)
from constructs import Construct


class CdkAppStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Single-table design: PK/SK strings (ITEM#, SNAP#, EDITION#, PROFILE, …).
        # Classic Table (not TableV2) → AWS::DynamoDB::Table for one region.
        self.table = dynamodb.Table(
            self,
            "BriefingTable",
            table_name="briefing",
            partition_key=dynamodb.Attribute(
                name="pk",
                type=dynamodb.AttributeType.STRING,
            ),
            sort_key=dynamodb.Attribute(
                name="sk",
                type=dynamodb.AttributeType.STRING,
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,  # RETAIN once data matters
        )

        # Bodies + curator traces. Name is account-unique via CDK; don't hardcode.
        self.bucket = s3.Bucket(
            self,
            "BriefingBodiesBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,  # RETAIN once data matters
            auto_delete_objects=True,  # required for DESTROY to empty the bucket
        )

        CfnOutput(self, "TableName", value=self.table.table_name)
        CfnOutput(self, "BucketName", value=self.bucket.bucket_name)
