#!/usr/bin/env python3
import os

import aws_cdk as cdk

from cdk_app.cdk_app_stack import CdkAppStack


app = cdk.App()
CdkAppStack(
    app,
    "BriefingStack",
    # Specialize to the account/region from your AWS CLI profile when ready to deploy:
    # env=cdk.Environment(
    #     account=os.getenv("CDK_DEFAULT_ACCOUNT"),
    #     region=os.getenv("CDK_DEFAULT_REGION"),
    # ),
)

app.synth()
