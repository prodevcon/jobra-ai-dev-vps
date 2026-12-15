# Use the same filtered proxy in Compose and in the prebuilt Serve image.
ARG TAILSCALE_IMAGE
FROM golang:1.26-alpine@sha256:d8fb4fff81351d1107e8cf6e1e542e556dcb78bb55e70631c65813e4a4e685dd AS build
WORKDIR /build
COPY egress.go egress_test.go ./
ENV CGO_ENABLED=0
RUN go test egress.go egress_test.go && go build -trimpath -o /egress egress.go

FROM ${TAILSCALE_IMAGE}
COPY --from=build /egress /usr/local/bin/workspace-egress
COPY tailscale-serve.json /config/serve.json
CMD ["/bin/sh","-ec","/usr/local/bin/workspace-egress & exec /usr/local/bin/containerboot"]
