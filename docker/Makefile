IMAGE_NAME=visual-lector-sandbox
TAG=0.1.0

.PHONY: build

build:
	cp ../requirements.txt .
	docker build -t $(IMAGE_NAME):$(TAG) -f Dockerfile ..
