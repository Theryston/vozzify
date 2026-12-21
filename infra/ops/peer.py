"""Enable regional Lightsail peering and find the AWS-managed route for this API."""
import ipaddress
import json
import time
from cloud import ROOT, aws, outputs, settings


def find_peer(routes, ip):
    for route in routes:
        if (route.get("VpcPeeringConnectionId") and route.get("State") == "active"
                and "DestinationCidrBlock" in route
                and ip in ipaddress.IPv4Network(route["DestinationCidrBlock"])):
            return route["VpcPeeringConnectionId"]
    return None


def main():
    settings()
    api = ipaddress.IPv4Address(outputs()["apiIp"])
    vpc = aws("ec2", "describe-vpcs", "--filters", "Name=is-default,Values=true")["Vpcs"][0]
    if vpc["CidrBlock"] != "172.31.0.0/16":
        raise SystemExit("Adapt the web subnet layout before enabling peering")
    if not aws("lightsail", "is-vpc-peered")["isPeered"]:
        aws("lightsail", "peer-vpc")
    for _ in range(30):
        tables = aws("ec2", "describe-route-tables", "--filters", "Name=association.main,Values=true",
                     "Name=vpc-id,Values=" + vpc["VpcId"])["RouteTables"]
        peer = find_peer(tables[0]["Routes"], api)
        if peer:
            (ROOT / ".local/network.json").write_text(json.dumps({
                "vpc": vpc["VpcId"], "peer": peer,
            }) + "\n")
            print("Lightsail peering route to the private API is active")
            return
        time.sleep(3)
    raise SystemExit("No private Lightsail route found in the default VPC")


if __name__ == "__main__":
    main()
