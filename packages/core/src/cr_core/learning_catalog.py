"""Reviewed public Markdown sources eligible for automatic preparation import."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LearningDocument:
    topic: str
    repository: str
    commit: str
    file: str = "README.md"

    @property
    def path(self) -> str:
        return f"/{self.repository}/{self.commit}/{self.file}"

    @property
    def url(self) -> str:
        return "https://raw.githubusercontent.com" + self.path

    @property
    def contents_target(self) -> str:
        return f"/repos/{self.repository}/contents/{self.file}?ref={self.commit}"


LEARNING_DOCUMENTS = (
    LearningDocument(
        "LangGraph", "langchain-ai/langgraph", "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
    ),
    LearningDocument("React", "react/react", "89d7b2b4afda0e557dca094fa571779259e853db"),
    LearningDocument(
        "Spring",
        "spring-projects/spring-petclinic",
        "500158f732419217507c7656904b8e6aa1bcc0d6",
        "README.md",
    ),
    LearningDocument(
        "Java",
        "doocs/advanced-java",
        "9ea42df9fa11f9db5617e9e0b863316f36939818",
        "docs/high-concurrency/how-to-limit-current.md",
    ),
)


def reviewed_learning_document(topic: str) -> LearningDocument | None:
    return next((document for document in LEARNING_DOCUMENTS if document.topic == topic), None)
